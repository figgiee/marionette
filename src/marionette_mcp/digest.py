"""Digest a whole motion at once: one timing chart and one sheet for a clip or a take.

An AI that looks at a reference one frame at a time thinks in separate poses, and the
motion it builds has no through-line. These tools turn the whole thing into one compact
read before any key is touched:

- ``digest_video``: a reference video or image sequence becomes one numbered sheet of the
  whole clip plus a motion-energy curve (where it holds, where it is fastest).
- ``digest_take``: motion in the scene (imported mocap, a library clip, or the AI's own
  take) becomes supports per frame, airborne phases, key pose candidates, the centre of
  mass height curve and root travel.
- ``compare_digests``: lines up a take's digest against the reference's and scores timing,
  supports, key poses and the curves, so "does it match the reference" is a number.

Every digest is also written to ``digest.json`` so it can be compared later by path.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from marionette_mcp.pipeline_tools import _sample, _scall, make_contact_sheet_file
from marionette_mcp.results import CompareDigestsResult, DigestTakeResult, typed
from marionette_mcp.server import mcp

BARS = "▁▂▃▄▅▆▇█"
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
FOOT_WORDS = ("foot", "toe", "ball", "heel")
_MAIN_POINT = re.compile(r"[\w ]*MainPoint\w*")


def is_main_point(name: str) -> bool:
    """A rig point controller such as ``hand_MainPoint_r``.

    Not the rig's helper objects that only carry such a name inside theirs: Cascy has 52
    ``EdgeView_pelvis_MainPoint<->stomach_MainPoint`` objects with no Position channel.
    """
    return bool(_MAIN_POINT.fullmatch(name))


_HEEL_POINT = re.compile(r"[\w ]*foot_Self0Point\w*")


def is_heel_point(name: str) -> bool:
    """The heel of a Cascadeur rig's foot, ``foot_Self0Point_l/r``: not a main point, but
    with the ball of the foot (``toe_``/``ball_MainPoint``) it is what touches the floor."""
    return bool(_HEEL_POINT.fullmatch(name))


def sole_points(names: list[str]) -> list[str]:
    """The points of the feet that touch the floor: heels and balls, never the ankles."""
    return [
        n
        for n in names
        if is_heel_point(n) or (is_main_point(n) and ("toe" in n.lower() or "ball" in n.lower()))
    ]


MAX_POINTS = 32
GROUND_REACH_CM = 15.0

# ----------------------------------------------------------------------------
# Pure helpers (unit-tested without Cascadeur)
# ----------------------------------------------------------------------------


def resample(values: list[float], n: int) -> list[float]:
    """Linear resample of ``values`` to ``n`` points (time-normalised)."""
    if not values:
        return [0.0] * n
    if len(values) == 1 or n == 1:
        return [float(values[0])] * n
    out = []
    for i in range(n):
        x = i * (len(values) - 1) / (n - 1)
        lo = int(math.floor(x))
        hi = min(lo + 1, len(values) - 1)
        out.append(values[lo] + (values[hi] - values[lo]) * (x - lo))
    return out


def sparkline(values: list[float], width: int = 48) -> str:
    """The curve's shape in one line of block characters."""
    if not values:
        return ""
    pts = resample(values, min(width, len(values)))
    lo, hi = min(pts), max(pts)
    if hi - lo < 1e-9:
        return BARS[0] * len(pts)
    return "".join(BARS[min(7, int((v - lo) / (hi - lo) * 7.999))] for v in pts)


def spans(flags: list[bool], frames: list[int]) -> list[list[int]]:
    """Runs of True as inclusive ``[first, last]`` frame spans."""
    out: list[list[int]] = []
    was_on = False
    for f, on in zip(frames, flags):
        if on and was_on:
            out[-1][1] = f
        elif on:
            out.append([f, f])
        was_on = on
    return out


def speeds(track: list[list[float]], fps: float, step: int = 1) -> list[float]:
    """Speed (cm/s) at each sample, central difference, one-sided at the ends."""
    n = len(track)
    if n < 2:
        return [0.0] * n
    dt = step / fps
    out = []
    for i in range(n):
        a, b = max(0, i - 1), min(n - 1, i + 1)
        out.append(math.dist(track[a], track[b]) / ((b - a) * dt))
    return out


def smooth(values: list[float], radius: int = 1) -> list[float]:
    if radius < 1 or len(values) < 3:
        return list(values)
    out = []
    for i in range(len(values)):
        win = values[max(0, i - radius) : i + radius + 1]
        out.append(sum(win) / len(win))
    return out


def _dedupe(frames: list[int], radius: int) -> list[int]:
    out: list[int] = []
    for f in sorted(set(frames)):
        if not out or f - out[-1] > radius:
            out.append(f)
    return out


def key_pose_frames(values: list[float], frames: list[int], radius: int) -> list[int]:
    """Where the motion pauses or turns: key pose candidates.

    Holds (runs near the slowest speed) give their first frame, and their last frame too
    when they last longer than ``4 * radius`` (a pose reached, held, then left). Dips that
    stand clear of their neighbours (a limb reversing mid-move) count as well. The first
    and last frames are always included: a clip starts and ends on a pose.
    """
    n = len(values)
    if n == 0:
        return []
    lo, hi = min(values), max(values)
    rng = hi - lo
    picks = [frames[0], frames[-1]]
    if rng < 1e-9:
        return _dedupe(picks, radius)
    low = lo + 0.15 * rng
    i = 0
    while i < n:
        if values[i] <= low:
            j = i
            while j + 1 < n and values[j + 1] <= low:
                j += 1
            run = range(i, j + 1)
            picks.append(frames[min(run, key=values.__getitem__)])
            if j - i > 4 * radius:
                picks += [frames[i], frames[j]]
            i = j + 1
        else:
            i += 1
    for i in range(n):
        win = [values[k] for k in range(max(0, i - radius), min(n, i + radius + 1)) if k != i]
        if win and values[i] < min(win) and max(win) - values[i] >= 0.2 * rng:
            picks.append(frames[i])
    return _dedupe(picks, radius)


def fastest_frames(values: list[float], frames: list[int], radius: int) -> list[int]:
    """Peaks of the motion curve that stand clear of their neighbours (the fast moments)."""
    n = len(values)
    if n < 3:
        return []
    lo, hi = min(values), max(values)
    rng = hi - lo
    if rng < 1e-9:
        return []
    picks = []
    for i in range(n):
        win = [values[k] for k in range(max(0, i - radius), min(n, i + radius + 1)) if k != i]
        if (
            win
            and values[i] >= max(win)
            and values[i] - min(win) >= 0.2 * rng
            and values[i] >= lo + 0.5 * rng
        ):
            picks.append(frames[i])
    return _dedupe(picks, radius)


def contact_flags(
    track: list[list[float]],
    fps: float,
    step: int = 1,
    height_tol_cm: float = 3.0,
    speed_cm_s: float = 25.0,
    floor_cm: float | None = None,
) -> list[bool]:
    """Where a point is planted: within ``height_tol_cm`` of its lowest height and slow."""
    if not track:
        return []
    floor = min(p[1] for p in track) if floor_cm is None else floor_cm
    sp = speeds(track, fps, step)
    return [p[1] <= floor + height_tol_cm and s <= speed_cm_s for p, s in zip(track, sp)]


def support_labels(contacts: dict[str, list[bool]], n: int) -> list[str]:
    """Per-frame support: which sides' feet/hands are planted, or ``airborne``."""
    labels = []
    for i in range(n):
        down = sorted(name for name, flags in contacts.items() if flags[i])
        if not down:
            labels.append("airborne")
            continue
        sides = []
        for name in down:
            low = name.lower()
            side = (
                "L"
                if low.endswith(("_l", ".l", "left"))
                else "R"
                if low.endswith(("_r", ".r", "right"))
                else ""
            )
            part = "hand" if "hand" in low else "foot"
            sides.append(f"{side} {part}".strip())
        uniq = sorted(set(sides))
        if uniq == ["L foot", "R foot"]:
            labels.append("both feet")
        else:
            labels.append(" + ".join(uniq))
    return labels


def label_runs(labels: list[str], frames: list[int]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for f, lab in zip(frames, labels):
        if out and out[-1]["support"] == lab:
            out[-1]["span"][1] = f
        else:
            out.append({"span": [f, f], "support": lab})
    return out


def _group_by_limb(names: list[str]) -> dict[str, list[str]]:
    """Group contact points by limb, so a foot planted on its toe still counts as the foot."""
    groups: dict[str, list[str]] = {}
    for name in names:
        low = name.lower()
        side = (
            "_l"
            if low.endswith(("_l", ".l", "left"))
            else "_r"
            if low.endswith(("_r", ".r", "right"))
            else ""
        )
        limb = "hand" if "hand" in low else "foot"
        groups.setdefault(f"{limb}{side}", []).append(name)
    return groups


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


# On a belt a low foot is planted unless it travels forward faster than this share of the
# belt's speed. A swinging foot crosses the stride against the belt, so it moves forward at
# about the belt's speed or more; a planted foot moves back, or is held, or slips a little.
BELT_SWING_SHARE = 0.75


def _longest_run(flags: list[bool]) -> tuple[int, int] | None:
    best, start = None, None
    for i, on in enumerate([*flags, False]):
        if on and start is None:
            start = i
        elif not on and start is not None:
            if best is None or i - 1 - start > best[1] - best[0]:
                best = (start, i - 1)
            start = None
    return best


def sole_floor(track: list[list[float]]) -> float:
    """The floor under a heel or ball: the height it rests at, not the lowest it ever gets.

    A sole point sits on the floor for a good part of every stride, so the height one
    sample in seven is at or under is the floor; a short dip under it (a ball pressed
    through the floor while the heel lifts) does not move it.
    """
    heights = sorted(p[1] for p in track)
    return heights[int(0.15 * (len(heights) - 1))]


def belt_contacts(
    track: list[list[float]],
    belt: list[float],
    height_tol_cm: float = 3.0,
    floor_cm: float | None = None,
) -> list[bool]:
    """Where a point is on the ground of a belt that moves ``belt`` (``[x, z]`` per sample).

    Planted means low (within ``height_tol_cm`` of the point's lowest height, or of
    ``floor_cm`` when the floor under it is known) and not swinging forward (see
    ``BELT_SWING_SHARE``). How fast the foot glides back does not
    matter: a foot that holds and then snaps is still on the ground, and how far it strays
    from the steady glide is the foot-slide check's business. A single frame out of a
    planted run, with the point still low, is taken as planted (an overshoot coming back).
    """
    speed = math.hypot(*belt)
    if not track or speed < 1e-6:
        return [False] * len(track)
    fwd = (-belt[0] / speed, -belt[1] / speed)
    low = (min(p[1] for p in track) if floor_cm is None else floor_cm) + height_tol_cm
    last = len(track) - 1
    flags = []
    for i, p in enumerate(track):
        a, c = track[max(0, i - 1)], track[min(last, i + 1)]
        span = max(1, min(last, i + 1) - max(0, i - 1))
        forward = ((c[0] - a[0]) * fwd[0] + (c[2] - a[2]) * fwd[1]) / span
        flags.append(p[1] <= low and forward <= BELT_SWING_SHARE * speed)
    for i in range(1, last):
        if not flags[i] and flags[i - 1] and flags[i + 1] and track[i][1] <= low:
            flags[i] = True
    return flags


FLAT_TOL_CM = 1.0


def _belt_from_flat_feet(
    tracks: dict[str, list[list[float]]], feet: list[str]
) -> list[float] | None:
    """The belt from each foot's longest stretch with heel and ball both on the floor."""
    dx = dz = 0.0
    steps = 0
    for members in _group_by_limb(feet).values():
        heels = [m for m in members if is_heel_point(m)]
        balls = [m for m in sole_points(members) if not is_heel_point(m)]
        if not heels or not balls:
            continue
        heel, ball = tracks[heels[0]], tracks[balls[0]]
        low_h = sole_floor(heel) + FLAT_TOL_CM
        low_b = sole_floor(ball) + FLAT_TOL_CM
        run = _longest_run([h[1] <= low_h and b[1] <= low_b for h, b in zip(heel, ball)])
        if run is None or run[1] - run[0] < 3:
            continue
        a, b = heel[run[0]], heel[run[1]]
        dx, dz, steps = dx + b[0] - a[0], dz + b[2] - a[2], steps + run[1] - run[0]
    return [dx / steps, dz / steps] if steps else None


def estimate_belt(
    tracks: dict[str, list[list[float]]], feet: list[str], height_tol_cm: float = 3.0
) -> list[float]:
    """The floor's speed under an in-place (treadmill) walk: ``[x, z]`` cm per sample.

    It is how far each foot travels over its longest stretch on the ground, divided by
    the length of that stretch, averaged over the feet. A walk that travels gives about
    zero; a walk in place gives the backward glide of the planted feet. Net travel is
    used, not the typical frame-to-frame move, because a keyed walk does not glide
    evenly: measured on Cascy, Cascadeur's AI in-between holds the stance foot for eight
    frames and then snaps it back, and the typical move of such a foot is zero.

    When a foot's heel and ball are both tracked, the belt is read while that foot is flat
    (both within ``FLAT_TOL_CM`` of their lowest): only then does the whole foot ride the
    floor. An ankle travels over the heel as the foot rolls flat and ahead of the ball as
    the heel lifts, so its travel over a stance is shorter than the belt's. Without heel
    and ball, ankle points (``foot`` in the name) are used when there are any.
    """
    feet = [f for f in feet if f in tracks and len(tracks[f]) > 1]
    flat = _belt_from_flat_feet(tracks, feet)
    if flat is not None:
        return flat
    feet = [f for f in feet if "foot" in f.lower() and not is_heel_point(f)] or feet

    def net(flags_of) -> list[float]:
        dx = dz = 0.0
        steps = 0
        for f in feet:
            run = _longest_run(flags_of(f))
            if run is None or run[1] - run[0] < 3:
                continue
            a, b = tracks[f][run[0]], tracks[f][run[1]]
            dx, dz, steps = dx + b[0] - a[0], dz + b[2] - a[2], steps + run[1] - run[0]
        return [dx / steps, dz / steps] if steps else [0.0, 0.0]

    def low(f: str) -> list[bool]:
        floor = min(p[1] for p in tracks[f]) + height_tol_cm
        return [p[1] <= floor for p in tracks[f]]

    # First every low frame, which also takes in the ends of the swing; then only the
    # frames that are planted on a belt of that rough speed.
    rough = net(low)
    if math.hypot(*rough) < 1e-6:
        return [0.0, 0.0]
    return net(lambda f: belt_contacts(tracks[f], rough, height_tol_cm))


def remove_belt(track: list[list[float]], belt: list[float]) -> list[list[float]]:
    """The same track on solid ground: the belt's glide taken back out, sample by sample."""
    return [[p[0] - belt[0] * i, p[1], p[2] - belt[1] * i] for i, p in enumerate(track)]


def belt_slides(
    track: list[list[float]],
    belt: list[float],
    frames: list[int],
    tolerance_cm: float = 0.0,
    height_tol_cm: float = 3.0,
    floor_cm: float | None = None,
    trim: int = 0,
) -> list[dict[str, Any]]:
    """Planted spans of a point on a belt, and how far it strays from the steady glide.

    For each span of three frames or more that ``belt_contacts`` calls planted, the glide
    is taken out and what is left is the slip: 0 for a foot that rides the belt, many
    centimetres for one that is held and then snapped back. Spans that slip more than
    ``tolerance_cm`` are returned as ``{"span": [first, last], "slide_cm": ...}``.
    ``trim`` leaves that many frames off each end of a span: the frame a heel comes down
    on and the frame a ball leaves on are low but not yet, or no longer, carried by the
    floor, and whether they fall inside the height tolerance is chance.
    """
    flags = belt_contacts(track, belt, height_tol_cm, floor_cm)
    still = remove_belt(track, belt)
    out = []
    for first, last in spans(flags, list(range(len(flags)))):
        first, last = first + trim, last - trim
        if last - first < 3:
            continue
        xs = [still[i][0] for i in range(first, last + 1)]
        zs = [still[i][2] for i in range(first, last + 1)]
        drift = math.hypot(max(xs) - min(xs), max(zs) - min(zs))
        if drift > tolerance_cm:
            out.append({"span": [frames[first], frames[last]], "slide_cm": round(drift, 2)})
    return out


def _supports(
    tracks: dict[str, list[list[float]]],
    contact_points: list[str],
    n: int,
    fps: float,
    step: int,
    contact_speed_cm_s: float,
    belt: list[float] | None = None,
) -> tuple[dict[str, list[bool]], list[str]]:
    # The ground is the lowest any contact point gets. A point that never comes within
    # GROUND_REACH_CM of it (a hand that stays up) is never a support; feet, toes and heels
    # each use their own lowest height, so ankle and toe heights both work. On a belt
    # (a walk in place) "slow" means nothing, so a point is planted by ``belt_contacts``.
    ground = min((p[1] for c in contact_points for p in tracks[c]), default=0.0)
    raw = {}
    for p in contact_points:
        own = min(q[1] for q in tracks[p])
        if own > ground + GROUND_REACH_CM:
            raw[p] = [False] * n
        elif belt is not None:
            # A heel or ball is low against the floor it rests on, not against a dip under it.
            floor = sole_floor(tracks[p]) if sole_points([p]) else None
            raw[p] = belt_contacts(tracks[p], belt, floor_cm=floor)
        else:
            raw[p] = contact_flags(tracks[p], fps, step, speed_cm_s=contact_speed_cm_s)
    limbs = {}
    for limb, members in _group_by_limb(contact_points).items():
        limbs[limb] = [any(raw[m][i] for m in members) for i in range(n)]
    return limbs, support_labels(limbs, n) if limbs else ["unknown"] * n


def digest_tracks(
    tracks: dict[str, list[list[float]]],
    frames: list[int],
    fps: float,
    step: int = 1,
    contact_points: list[str] | None = None,
    com: str | None = None,
    root: str | None = None,
    contact_speed_cm_s: float = 25.0,
    in_place: bool | None = False,
) -> dict[str, Any]:
    """The whole take in one read: supports, phases, key pose candidates and curves.

    ``in_place`` is for a walk or run on the spot, where planted feet glide back like on
    a treadmill: a low foot is then a support unless it is swinging forward, and
    ``in_place.worst_slip`` says how far the worst planted foot strays from a steady
    glide (a foot that is held and then snapped back strays by many cm). It is read where
    the foot touches the floor, at the heel and at the ball, while each is down; at the
    ankle only on a rig that tracks neither. ``None`` detects it
    (nothing counts as planted, yet the lowest foot moves at a steady speed).
    """
    n = len(frames)
    contact_points = [p for p in (contact_points or []) if p in tracks]
    limbs, supports = _supports(tracks, contact_points, n, fps, step, contact_speed_cm_s)
    belt = None
    if in_place is not False and contact_points:
        feet = [p for p in contact_points if any(w in p.lower() for w in FOOT_WORDS)]
        found = estimate_belt(tracks, feet)
        speed = math.hypot(*found) * fps / step
        mostly_air = supports.count("airborne") > n / 2
        if speed > contact_speed_cm_s and (in_place or mostly_air):
            limbs, supports = _supports(
                tracks, contact_points, n, fps, step, contact_speed_cm_s, belt=found
            )
            belt = {"cm_per_frame": [round(v / step, 2) for v in found], "cm_s": round(speed, 1)}
            # Slip is read where the foot touches the floor: the heel and the ball. Only a
            # rig that tracks neither is read at its ankles.
            ankles = [p for p in feet if "foot" in p.lower()] or feet
            # A heel or ball counts as down only within FLAT_TOL_CM of the floor under it:
            # a heel about to land, a ball still coming down as the foot rolls flat or
            # already lifting onto the toe tip does not carry the foot yet, or any more.
            # The first and last frame of each stretch are left out for the same reason.
            soles = sole_points(feet)
            slips = {
                p: belt_slides(tracks[p], found, frames, 0.0, FLAT_TOL_CM, sole_floor(tracks[p]), 1)
                for p in soles
            } or {p: belt_slides(tracks[p], found, frames) for p in ankles}
            worst = max(
                ((sl["slide_cm"], p, sl["span"]) for p, found_ in slips.items() for sl in found_),
                default=None,
            )
            if worst:
                belt["worst_slip"] = {"point": worst[1], "span": worst[2], "cm": worst[0]}
    body = [sum(col) / len(col) for col in zip(*(speeds(t, fps, step) for t in tracks.values()))]
    body_s = smooth(body, 1)
    radius = max(2, round(0.12 * fps / step))  # ~4 frames at 30 fps
    holds = key_pose_frames(body_s, frames, radius)
    fastest = fastest_frames(body_s, frames, radius)
    out: dict[str, Any] = {
        "frames": [frames[0], frames[-1]],
        "fps": fps,
        "step": step,
        "duration_s": round((frames[-1] - frames[0]) / fps, 3),
        "supports": label_runs(supports, frames),
        "contacts": {limb: spans(flags, frames) for limb, flags in limbs.items()},
        "airborne": [r["span"] for r in label_runs(supports, frames) if r["support"] == "airborne"],
        "key_pose_candidates": holds,
        "fastest_frames": fastest,
        "body_speed_cm_s": [round(v, 1) for v in body_s],
        "per_frame_support": supports,
    }
    if belt:
        out["in_place"] = belt
    if com and com in tracks:
        h = [p[1] for p in tracks[com]]
        out["com_height_cm"] = [round(v, 1) for v in h]
    if root and root in tracks:
        a, b = tracks[root][0], tracks[root][-1]
        out["root_travel_cm"] = {
            "x": round(b[0] - a[0], 1),
            "y": round(b[1] - a[1], 1),
            "z": round(b[2] - a[2], 1),
            "path": round(sum(math.dist(p, q) for p, q in zip(tracks[root], tracks[root][1:])), 1),
        }
    out["chart"] = take_chart(out)
    return out


def take_chart(d: dict[str, Any]) -> str:
    """The digest as a few lines a model reads in one pass."""
    a, b = d["frames"]
    lines = [f"Take {a}-{b} ({b - a + 1} frames, {d['duration_s']} s at {d['fps']:g} fps)"]
    sup = " | ".join(f"{r['span'][0]}-{r['span'][1]} {r['support']}" for r in d["supports"])
    lines.append(f"Supports    {sup}")
    if d.get("in_place"):
        line = (
            f"In place    planted feet glide back at {d['in_place']['cm_s']:g} cm/s; "
            "a low foot counts as planted unless it swings forward"
        )
        slip = d["in_place"].get("worst_slip")
        if slip:
            line += (
                f". Worst slip against a steady glide: {slip['cm']:g} cm "
                f"({slip['point']}, frames {slip['span'][0]}-{slip['span'][1]})"
            )
        lines.append(line)
    lines.append("Key poses   " + ", ".join(str(f) for f in d["key_pose_candidates"]))
    lines.append("Fastest     " + ", ".join(str(f) for f in d["fastest_frames"]))
    speed = d["body_speed_cm_s"]
    if speed:
        peak = max(range(len(speed)), key=speed.__getitem__)
        lines.append(
            f"Body speed  {sparkline(speed)}  (peak {speed[peak]:.0f} cm/s "
            f"@ {a + peak * d['step']})"
        )
    if "com_height_cm" in d:
        h = d["com_height_cm"]
        lo = min(range(len(h)), key=h.__getitem__)
        hi = max(range(len(h)), key=h.__getitem__)
        lines.append(
            f"CoM height  {sparkline(h)}  (min {h[lo]:.0f} cm @ {a + lo * d['step']}, "
            f"max {h[hi]:.0f} cm @ {a + hi * d['step']})"
        )
    if "root_travel_cm" in d:
        r = d["root_travel_cm"]
        lines.append(
            f"Root travel x {r['x']:+.0f}, y {r['y']:+.0f}, z {r['z']:+.0f} cm "
            f"(path {r['path']:.0f} cm)"
        )
    return "\n".join(lines)


def _pearson(a: list[float], b: list[float]) -> float | None:
    n = len(a)
    if n < 3:
        return None
    ma, mb = sum(a) / n, sum(b) / n
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((y - mb) ** 2 for y in b)
    if va < 1e-12 or vb < 1e-12:
        return None
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / math.sqrt(va * vb)


def _curve(d: dict[str, Any]) -> list[float]:
    """How much is moving over time: body speed for a take, motion energy for a video."""
    return d.get("body_speed_cm_s") or d.get("motion_energy") or []


def _key_fractions(d: dict[str, Any]) -> list[float]:
    """Key pose times as fractions of the clip: key frames for a take, holds for a video."""
    if "key_pose_candidates" in d and "frames" in d:
        a, b = d["frames"]
        return [(f - a) / max(b - a, 1) for f in d["key_pose_candidates"]]
    dur = d.get("duration_s") or 0
    return [t / dur for t in d.get("hold_times_s", [])] if dur else []


SEAM_MERGE_FRAC = 0.08  # key poses closer than this across a loop's seam are one pose


def _one_per_pose(fractions: list[float], tol: float = SEAM_MERGE_FRAC) -> list[float]:
    """Key pose times of a loop, each pose once. A loop's first and last frame are the same
    pose: the walk tutorial's digest lists the hold at its seam at 0.0 and at 0.935 of the
    cycle, and a take keyed on frame 0 and on its last frame lists it at 0 and 1. Counted
    twice, one take key has to be near both, and the two offsets differ by the gap."""
    folded = sorted(f % 1.0 for f in fractions)
    groups: list[list[float]] = []
    for f in folded:
        if groups and f - groups[-1][-1] < tol:
            groups[-1].append(f)
        else:
            groups.append([f])
    if len(groups) > 1 and groups[0][0] + 1.0 - groups[-1][-1] < tol:
        groups[0] = [f - 1.0 for f in groups.pop()] + groups[0]
    return sorted(round((sum(g) / len(g)) % 1.0, 4) for g in groups)


def _roll(values: list[Any], shift: int) -> list[Any]:
    return values[shift:] + values[:shift] if shift else values


def _best_shift(ref: list[float], take: list[float]) -> int:
    """The circular shift of ``take`` (in bins) that lines its curve up best with ``ref``."""
    scores = [(_pearson(ref, _roll(take, s)), s) for s in range(len(take))]
    valid = [(r, s) for r, s in scores if r is not None]
    return max(valid)[1] if valid else 0


def compare(
    reference: dict[str, Any],
    take: dict[str, Any],
    bins: int = 100,
    cyclic: bool = False,
    shift_frac: float | None = None,
) -> dict[str, Any]:
    """Score how well a take follows a reference, on what both digests have.

    ``cyclic`` is for loops (a walk cycle, a clip the tutorial plays on repeat): the take
    may start anywhere in the loop, so it is first shifted to line up best with the
    reference, and key pose distances wrap around. ``phase_shift_frac`` says by how much.
    ``shift_frac`` sets that shift instead of searching for it, for a loop whose alignment
    is known another way (a walk's left heel strike put on the tutorial's): a walk's two
    steps are mirror images, so its motion curve fits about as well half a cycle off.
    """
    out: dict[str, Any] = {"checks": {}}
    rd, td = reference.get("duration_s") or 0, take.get("duration_s") or 0
    if rd and td:
        out["duration_ratio"] = round(td / rd, 3)
        out["checks"]["duration_within_10pct"] = abs(td / rd - 1) <= 0.10
    rc, tc = _curve(reference), _curve(take)
    shift = 0
    if rc and tc:
        rr, tr = resample(rc, bins), resample(tc, bins)
        if cyclic:
            if shift_frac is None:
                shift = _best_shift(rr, tr)
            else:
                shift = round((shift_frac % 1.0) * bins) % bins
            out["phase_shift_frac"] = round(shift / bins, 3)
        r = _pearson(rr, _roll(tr, shift))
        out["motion_curve_correlation"] = None if r is None else round(r, 3)
        if r is not None:
            out["checks"]["motion_curve_corr_0.7"] = r >= 0.7
    rs, ts = reference.get("per_frame_support"), take.get("per_frame_support")
    if rs and ts:
        ri = [rs[min(len(rs) - 1, int(i * len(rs) / bins))] for i in range(bins)]
        ti = _roll([ts[min(len(ts) - 1, int(i * len(ts) / bins))] for i in range(bins)], shift)
        agree = sum(a == b for a, b in zip(ri, ti)) / bins
        out["support_agreement"] = round(agree, 3)
        out["checks"]["supports_agree_80pct"] = agree >= 0.8
    rk, tk = _key_fractions(reference), _key_fractions(take)
    if rk and tk:
        frames_per_unit = (
            (take["frames"][1] - take["frames"][0]) if "frames" in take else (td * 30.0)
        )
        if cyclic:
            rk = _one_per_pose(rk)
            tk = [(t - shift / bins) % 1.0 for t in _one_per_pose(tk)]

        def gap(r: float, t: float) -> float:
            d = abs(r - t)
            return min(d, 1.0 - d) if cyclic else d

        offsets = [min(gap(r, t) for t in tk) * frames_per_unit for r in rk]
        out["key_pose_offsets_frames"] = [round(o, 1) for o in offsets]
        out["key_pose_max_offset_frames"] = round(max(offsets), 1)
        out["checks"]["key_poses_within_2_frames"] = max(offsets) <= 2.0
    rh, th = reference.get("com_height_cm"), take.get("com_height_cm")
    if rh and th:
        r = _pearson(resample(rh, bins), _roll(resample(th, bins), shift))
        out["com_height_correlation"] = None if r is None else round(r, 3)
        rr, tr = max(rh) - min(rh), max(th) - min(th)
        if rr > 1e-6:
            out["com_range_ratio"] = round(tr / rr, 3)
            out["checks"]["com_range_within_25pct"] = abs(tr / rr - 1) <= 0.25
    out["passed"] = bool(out["checks"]) and all(out["checks"].values())
    return out


# ----------------------------------------------------------------------------
# Video and image sequences
# ----------------------------------------------------------------------------


def _ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise RuntimeError("ffmpeg is not on PATH; install it (winget install ffmpeg) and retry")
    return exe


def _probe(path: Path) -> tuple[float, float]:
    """(duration_s, fps) from ffmpeg's banner; no ffprobe needed."""
    proc = subprocess.run(
        [_ffmpeg(), "-hide_banner", "-i", str(path)], capture_output=True, text=True, check=False
    )
    text = proc.stderr
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if not m:
        raise RuntimeError(f"could not read the duration of {path}: {text[-300:]}")
    duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    f = re.search(r"(\d+(?:\.\d+)?)\s*fps", text)
    return duration, float(f.group(1)) if f else 30.0


def _energy_from_gray(frames: list[Any]) -> list[float]:
    import numpy as np

    out = [0.0]
    for a, b in zip(frames, frames[1:]):
        out.append(float(np.mean(np.abs(b.astype("float32") - a.astype("float32")))))
    if len(out) > 1:
        out[0] = out[1]
    return out


def _video_energy(path: Path, start: float, end: float, rate: float) -> list[float]:
    import numpy as np

    w, h = 96, 54
    proc = subprocess.run(
        [
            _ffmpeg(),
            "-v",
            "error",
            "-ss",
            f"{start:.3f}",
            "-to",
            f"{end:.3f}",
            "-i",
            str(path),
            "-vf",
            f"fps={rate},scale={w}:{h},format=gray",
            "-f",
            "rawvideo",
            "-",
        ],
        capture_output=True,
        check=True,
    )
    data = np.frombuffer(proc.stdout, dtype=np.uint8)
    count = len(data) // (w * h)
    return _energy_from_gray([data[i * w * h : (i + 1) * w * h] for i in range(count)])


def _video_stills(
    path: Path, start: float, end: float, count: int, out: Path, width: int = 480
) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    rate = count / max(end - start, 1e-3)
    subprocess.run(
        [
            _ffmpeg(),
            "-v",
            "error",
            "-y",
            "-ss",
            f"{start:.3f}",
            "-to",
            f"{end:.3f}",
            "-i",
            str(path),
            "-vf",
            # No wider than the source: scaling a small clip up only blurs it.
            f"fps={rate:.6f},scale='min({int(width)},iw)':-2",
            "-frames:v",
            str(count),
            str(out / "still_%03d.png"),
        ],
        check=True,
        capture_output=True,
    )
    return sorted(out.glob("still_*.png"))


@mcp.tool()
def digest_video(
    path: str,
    frames: int = 24,
    columns: int = 6,
    start_s: float | None = None,
    end_s: float | None = None,
    out_dir: str | None = None,
    still_width: int = 480,
) -> dict:
    """Digest a reference video or image folder whole: one numbered sheet plus a timing chart.

    Read this before planning a move from a reference. ``sheet`` shows ``frames`` evenly
    spaced stills of the whole clip (or ``start_s``..``end_s``), each labelled with its
    time and source frame, so the motion can be read as one sequence instead of separate
    poses. ``motion_energy`` is how much the picture changes over time: low points are
    holds and extremes (key pose candidates, ``hold_times_s``), peaks are the fastest
    moments. A folder of images is treated as a clip at 24 fps.

    Next: plan the whole move from the chart (which poses on which frames, which
    contacts), then block it. ``compare_digests`` checks a take against this digest.
    ``still_width`` is how wide the saved stills of a video are, in px (never wider than
    the video); raise it when the stills will be looked at one by one.
    """
    src = Path(path)
    if not src.exists():
        raise FileNotFoundError(path)
    out = Path(out_dir) if out_dir else Path(tempfile.mkdtemp(prefix="marionette-digest-"))
    out.mkdir(parents=True, exist_ok=True)
    if src.is_dir():
        images = sorted(p for p in src.iterdir() if p.suffix.lower() in IMAGE_EXTS)
        if not images:
            raise ValueError(f"no images in {src}")
        fps = 24.0
        duration = (len(images) - 1) / fps
        import numpy as np
        from PIL import Image

        gray = [np.asarray(Image.open(p).convert("L").resize((96, 54))).reshape(-1) for p in images]
        energy = _energy_from_gray(gray)
        energy_rate = fps
        idx = sorted({round(i * (len(images) - 1) / max(frames - 1, 1)) for i in range(frames)})
        stills = [images[i] for i in idx]
        times = [i / fps for i in idx]
        source_frames = idx
        start = 0.0
    else:
        duration_full, fps = _probe(src)
        start = max(0.0, start_s or 0.0)
        end = min(duration_full, end_s if end_s is not None else duration_full)
        if end <= start:
            raise ValueError("end_s must be after start_s")
        duration = end - start
        energy_rate = min(fps, 15.0)
        energy = _video_energy(src, start, end, energy_rate)
        stills = _video_stills(src, start, end, frames, out / "stills", still_width)
        step = duration / max(len(stills), 1)
        times = [start + i * step for i in range(len(stills))]
        source_frames = [round(t * fps) for t in times]
    labels = [f"#{i + 1}  t={t:.2f}s  f{fr}" for i, (t, fr) in enumerate(zip(times, source_frames))]
    sheet = make_contact_sheet_file(list(stills), out / "sheet.png", columns, labels, 320)
    sm = smooth(energy, 1)
    eframes = list(range(len(sm)))
    radius = max(2, round(0.12 * energy_rate))
    holds = [start + i / energy_rate for i in key_pose_frames(sm, eframes, radius)]
    peaks = [start + i / energy_rate for i in fastest_frames(sm, eframes, radius)]
    digest: dict[str, Any] = {
        "kind": "video",
        "source": str(src),
        "duration_s": round(duration, 3),
        "source_fps": fps,
        "sheet": str(sheet),
        "stills": [
            {"t": round(t - start, 3), "frame": fr, "path": str(path)}
            for t, fr, path in zip(times, source_frames, stills)
        ],
        "motion_energy": [round(v, 3) for v in sm],
        "energy_rate": energy_rate,
        "hold_times_s": [round(t - start, 3) for t in holds],
        "peak_times_s": [round(t - start, 3) for t in peaks],
    }
    digest["chart"] = "\n".join(
        [
            f"Clip {digest['duration_s']} s at {fps:g} fps ({len(stills)} stills on the sheet)",
            f"Motion      {sparkline(sm)}",
            "Holds (s)   " + ", ".join(f"{t:.2f}" for t in digest["hold_times_s"]),
            "Fastest (s) " + ", ".join(f"{t:.2f}" for t in digest["peak_times_s"]),
            f"At 30 fps the clip is {round(duration * 30)} frames; holds land on frames "
            + ", ".join(str(round(t * 30)) for t in digest["hold_times_s"]),
        ]
    )
    digest["digest_json"] = str(_write(digest, out))
    return digest


# ----------------------------------------------------------------------------
# Takes in the scene
# ----------------------------------------------------------------------------


def _default_points() -> tuple[list[str], list[str], str | None, str | None]:
    names = [o["name"] for o in _scall("objects_list").get("objects", []) if o.get("name")]
    mains = [n for n in names if is_main_point(n) or is_heel_point(n)]
    contacts = [n for n in mains if any(w in n.lower() for w in FOOT_WORDS + ("hand",))]
    com = next((n for n in names if n.lower() == "center of mass"), None)
    root = next((n for n in mains if "pelvis" in n.lower()), None)
    # Hands, feet and the pelvis first: on a rig with more points than MAX_POINTS they
    # must not be the ones cut off.
    first = contacts + ([root] if root else [])
    ordered = first + [n for n in mains if n not in first]
    points = ordered[: MAX_POINTS - 1] + ([com] if com else [])
    return points, contacts, com, root


@mcp.tool()
def digest_take(
    frame_start: int,
    frame_end: int,
    points: list[str] | None = None,
    contact_points: list[str] | None = None,
    fps: float = 30.0,
    frame_step: int = 1,
    contact_speed_cm_s: float = 25.0,
    out_dir: str | None = None,
    in_place: bool | None = None,
) -> DigestTakeResult:
    """Digest the motion in the scene whole: supports, phases, key poses and curves.

    Use it on imported mocap or a reference clip before editing, and on your own take
    after a pass. ``chart`` is the whole take in a few lines: which hands and feet are
    planted on which frames (and airborne spans), key pose candidates (where the body
    slows: holds and extremes), the fastest frames, body speed and centre of mass height
    curves, and root travel. Defaults sample every ``*MainPoint*`` plus ``Center of Mass``;
    hands and feet count as contacts when within 3 cm of their lowest point and slower
    than ``contact_speed_cm_s``. ``compare_digests`` scores a take against a reference.

    A walk or run on the spot (planted feet gliding back at a steady speed) is detected and
    its supports are read with the glide removed; the chart says so. ``in_place=True``
    forces that reading and ``False`` turns it off.
    """
    if frame_end <= frame_start:
        raise ValueError("frame_end must be after frame_start")
    d_points, d_contacts, com, root = _default_points()
    points = (points or d_points)[:MAX_POINTS]
    contact_points = contact_points or [p for p in d_contacts if p in points]
    if not points:
        raise ValueError("no points to sample: pass points=[...]")
    tracks = _sample(points, frame_start, frame_end, frame_step)
    frames = list(range(frame_start, frame_end + 1, frame_step))
    digest = digest_tracks(
        tracks,
        frames,
        fps,
        frame_step,
        contact_points=contact_points,
        com=com if com in points else None,
        root=root if root in points else None,
        contact_speed_cm_s=contact_speed_cm_s,
        in_place=in_place,
    )
    digest["kind"] = "take"
    out = Path(out_dir) if out_dir else Path(tempfile.mkdtemp(prefix="marionette-digest-"))
    digest["digest_json"] = str(_write(digest, out))
    digest.pop("per_frame_support", None)  # in the file; too long for the reply
    digest["body_speed_cm_s"] = f"{len(frames)} values in digest_json"
    if "com_height_cm" in digest:
        digest["com_height_cm"] = f"{len(frames)} values in digest_json"
    return typed(DigestTakeResult, digest)


def _write(digest: dict[str, Any], out: Path) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    path = out / "digest.json"
    path.write_text(json.dumps(digest, indent=1, ensure_ascii=False), encoding="utf-8")
    return path


@mcp.tool()
def compare_digests(
    reference_json: str, take_json: str, cyclic: bool = False
) -> CompareDigestsResult:
    """Score a take against a reference, from two ``digest.json`` files.

    Works on whatever both digests have: duration, the motion curve (body speed vs the
    video's motion energy), per-frame supports, key pose timing (as fractions of the clip,
    reported in take frames) and the centre of mass height curve. ``checks`` lists each
    pass/fail against the benchmark's starting thresholds; ``passed`` is all of them.
    Numbers say whether the timing and weight match; still look at both sheets.
    ``cyclic=True`` for loops (walk and run cycles): the take may start at any point of
    the loop, so it is lined up with the reference first.
    """
    ref = json.loads(Path(reference_json).read_text(encoding="utf-8"))
    take = json.loads(Path(take_json).read_text(encoding="utf-8"))
    return typed(CompareDigestsResult, compare(ref, take, cyclic=cyclic))
