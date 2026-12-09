"""Measure a take and lint it before the physics pass.

The Ada dash vault failed its first AutoPhysics run because the keyed poses were
not physically possible: the planted foot moved 90 cm between two keys and the
airborne phase did not match the height gained. These tools catch that from
numbers before a solve, and say why.
"""

from __future__ import annotations

import math
from typing import Any

from marionette_mcp.pipeline_tools import _sample, _scall
from marionette_mcp.results import LintTakeResult, typed
from marionette_mcp.server import mcp

GRAVITY_CM_S2 = 981.0


def _speeds(track: list[list[float]], fps: float, step: int) -> list[float]:
    dt = step / fps
    return [round(math.dist(a, b) / dt, 1) for a, b in zip(track, track[1:])]


@mcp.tool()
def measure_motion(
    points: list[str],
    frame_start: int,
    frame_end: int,
    frame_step: int = 1,
    fps: float = 30.0,
    contact_height_cm: float | None = None,
) -> dict:
    """Per-frame world positions and speeds of named points, plus ground contact.

    ``points``: up to 32 objects (controller points, joints, ``Center of Mass``).
    Speeds are cm/s at ``fps``. With ``contact_height_cm`` (for feet, the rig's
    ankle height plus 2-3 cm), each point also reports the frame spans where it is
    at or below that height, which is how the take's supports and airborne phases
    look from the numbers.
    """
    tracks = _sample(points, frame_start, frame_end, frame_step)
    frames = list(range(frame_start, frame_end + 1, frame_step))
    out: dict[str, Any] = {"frames": frames, "fps": fps, "points": {}}
    for name, track in tracks.items():
        speeds = _speeds(track, fps, frame_step)
        entry: dict[str, Any] = {
            "positions": [[round(c, 2) for c in p] for p in track],
            "speed_cm_s": speeds,
            "peak_speed_cm_s": max(speeds, default=0.0),
            "min_height_cm": round(min(p[1] for p in track), 2),
            "max_height_cm": round(max(p[1] for p in track), 2),
        }
        if contact_height_cm is not None:
            low = [f for f, p in zip(frames, track) if p[1] <= contact_height_cm]
            entry["low_spans"] = _spans(low, frame_step)
        out["points"][name] = entry
    return out


def _spans(frames: list[int], step: int = 1) -> list[list[int]]:
    spans: list[list[int]] = []
    for f in frames:
        if spans and f - spans[-1][1] <= step:
            spans[-1][1] = f
        else:
            spans.append([f, f])
    return spans


def lint_tracks(
    tracks: dict[str, list[list[float]]],
    frames: list[int],
    contacts: dict[str, list[list[int]]],
    com_point: str,
    gravity_per_frame: float,
    slide_tolerance_cm: float = 2.0,
    ballistic_tolerance: float = 0.35,
    in_place: bool = False,
    measured_at: dict[str, str] | None = None,
    min_arc_error_cm: float = 3.0,
) -> list[dict]:
    """Pure check over sampled tracks; returns a list of problems with reasons.

    ``in_place`` is a walk or run on the spot: a planted foot rides the floor backward at
    one steady speed, so it is checked against that glide, along the floor only.
    ``measured_at`` names, for a contact, the point whose track is checked in its place
    (in place, an ankle's heel: see ``heel_stand_ins``). An airborne phase is flagged when
    its peak misses the ballistic peak by more than ``ballistic_tolerance`` (relative) and
    by more than ``min_arc_error_cm``.
    """
    problems: list[dict] = []
    index = {f: i for i, f in enumerate(frames)}

    for name, spans in contacts.items():
        at = (measured_at or {}).get(name, name) if in_place else name
        if at not in tracks:
            continue
        track = tracks[at]
        for a, b in spans:
            idx = [index[f] for f in range(a, b + 1) if f in index]
            if len(idx) < 2:
                continue
            anchor = track[idx[0]]
            if in_place:
                # Against a straight glide from the span's first frame to its last.
                end, n = track[idx[-1]], idx[-1] - idx[0]
                drift = max(
                    math.hypot(
                        track[i][0] - (anchor[0] + (end[0] - anchor[0]) * (i - idx[0]) / n),
                        track[i][2] - (anchor[2] + (end[2] - anchor[2]) * (i - idx[0]) / n),
                    )
                    for i in idx
                )
                where = f" (measured at its heel, {at})" if at != name else ""
                why = (
                    f"{name} is a support from {a} to {b} but strays {drift:.1f} cm from a "
                    f"steady glide{where}. On a walk in place the part of the foot that is "
                    "on the floor moves back at one speed: the heel from the heel strike, "
                    "the ball of the foot while the heel lifts. Place the ankle so that "
                    "point stays on the glide."
                )
            else:
                drift = max(math.dist(anchor, track[i]) for i in idx)
                why = (
                    f"{name} is a support from {a} to {b} but moves {drift:.1f} cm. "
                    "Hold its world position across the span (same position on both keys). "
                    "If this is a walk or run on the spot, pass in_place=True: the planted foot is "
                    "then checked against its steady glide."
                )
            if drift > slide_tolerance_cm:
                problems.append(
                    {
                        "kind": "planted_point_slides",
                        "point": name,
                        "span": [a, b],
                        "drift_cm": round(drift, 2),
                        "why": why,
                    }
                )

    supported = set()
    for spans in contacts.values():
        for a, b in spans:
            supported.update(range(a, b + 1))
    airborne = _spans(
        [f for f in frames if f not in supported], frames[1] - frames[0] if len(frames) > 1 else 1
    )
    if com_point in tracks:
        com = tracks[com_point]
        for a, b in airborne:
            if a == frames[0] or b == frames[-1]:
                continue  # clip edges: no takeoff or landing inside the range
            t = b - a + 2  # frames between the last support frame and the next one
            i0, i1 = index[a], index[b]
            takeoff = com[index[a - 1]] if (a - 1) in index else com[i0]
            landing = com[index[b + 1]] if (b + 1) in index else com[i1]
            heights = [p[1] for p in com[i0 : i1 + 1]]
            rise = max(heights) - takeoff[1]
            # ballistic launch that leaves at the takeoff height and arrives at the landing
            # height after t frames: v0 = dy / t + g t / 2, apex rise = v0^2 / 2g
            v0 = (landing[1] - takeoff[1]) / t + gravity_per_frame * t / 2.0
            expected = max(v0, 0.0) ** 2 / (2.0 * gravity_per_frame)
            # No ratio when a ballistic body would not rise at all (a one-frame gap between
            # supports): infinity is not valid JSON and says nothing useful.
            ratio = rise / expected if expected > 1e-6 else None
            entry = {
                "kind": "airborne_phase",
                "span": [a, b],
                "frames": t,
                "rise_cm": round(rise, 2),
                "ballistic_rise_cm": round(expected, 2),
                "ratio": round(ratio, 2) if ratio is not None else None,
            }
            # A few centimetres either way is noise for a stumble or a shuffle step, whatever
            # the ratio says (a 2-frame gap with a 1.6 cm drop read as ratio infinity).
            off_cm = abs(rise - expected)
            relative_off = ratio is None or abs(ratio - 1) > ballistic_tolerance
            if relative_off and off_cm > min_arc_error_cm:
                entry["why"] = (
                    f"Airborne for {t} frames from this takeoff to this landing height, a "
                    f"ballistic body peaks {expected:.1f} cm above takeoff; {com_point} peaks "
                    f"{rise:.1f} cm above it. "
                    + (
                        "The flight is too long for the height: shorten it or raise the arc."
                        if rise < expected
                        else "The arc is too high for the flight time: "
                        "lengthen it or lower the arc."
                    )
                )
            problems.append(entry)
    return problems


def heel_stand_ins(contacts: dict[str, Any], names: set[str] | list[str]) -> dict[str, str]:
    """For each ankle contact, the heel point of the same foot when the rig has one.

    An ankle is never on the floor. While a foot rolls from the heel onto the sole the
    heel rides the floor and the ankle travels over it, so on a walk in place an ankle that
    is exactly on the glide means a heel that skates. Cascadeur's rigs carry the heel as
    ``foot_Self0Point_l/r``.
    """
    out = {}
    for name in contacts:
        heel = name.replace("foot_MainPoint", "foot_Self0Point")
        if heel != name and heel in names:
            out[name] = heel
    return out


def looks_in_place(
    tracks: dict[str, list[list[float]]],
    frames: list[int],
    contacts: dict[str, list[list[int]]],
    com_point: str,
) -> bool:
    """Whether the take is a walk or run on the spot, read from the tracks.

    On the spot every planted point glides the same way at about the same speed while the
    body stays where it is. In a walk that travels the planted feet hold still.
    """
    index = {f: i for i, f in enumerate(frames)}
    glides = []
    for name, spans in contacts.items():
        track = tracks.get(name)
        if not track:
            continue
        for a, b in spans:
            idx = [index[f] for f in range(a, b + 1) if f in index]
            if len(idx) < 3:
                continue
            n = idx[-1] - idx[0]
            p, q = track[idx[0]], track[idx[-1]]
            glides.append(((q[0] - p[0]) / n, (q[2] - p[2]) / n))
    if len(glides) < 2:
        return False
    mx = sum(g[0] for g in glides) / len(glides)
    mz = sum(g[1] for g in glides) / len(glides)
    speed = math.hypot(mx, mz)
    if speed < 0.5:  # cm a frame: planted feet that hold still
        return False
    if any(g[0] * mx + g[1] * mz < 0.7 * speed * math.hypot(*g) for g in glides):
        return False  # not one belt
    com = tracks.get(com_point)
    if not com:
        return True
    travel = math.hypot(com[-1][0] - com[0][0], com[-1][2] - com[0][2])
    return travel < 0.25 * speed * (len(frames) - 1)


@mcp.tool()
def lint_take(
    frame_start: int = 0,
    frame_end: int | None = None,
    contacts: dict[str, list[list[int]]] | None = None,
    com_point: str = "pelvis_MainPoint",
    slide_tolerance_cm: float = 2.0,
    ballistic_tolerance: float = 0.35,
    in_place: bool | None = None,
    min_arc_error_cm: float = 3.0,
) -> LintTakeResult:
    """Check a blocked take for physically impossible motion before running physics.

    For a walk or run on the spot (a treadmill cycle) the planted feet glide backward at
    one speed. Left out, ``in_place`` is read from the take (every planted point gliding
    the same way while the body stays put) and reported as ``in_place_detected``; pass
    True or False to say it yourself. On the spot the feet are checked against that glide
    instead of against standing still. An ankle contact (``foot_MainPoint``) is then measured at its
    heel (``foot_Self0Point``) when the rig has one, because the heel is what rides the
    floor from the heel strike on; give the ball of the foot (``toe_MainPoint``) a span that
    starts when the foot is flat.

    ``contacts`` maps support points to the frame spans they carry weight, the same
    spans you give ``set_fulcrum_spans``. The lint reports:

    - ``planted_point_slides``: a support point that moves more than
      ``slide_tolerance_cm`` during its span (feet skating between keys).
    - ``airborne_phase``: for each span with no support, how far ``com_point``
      rises compared with a ballistic arc under the scene's gravity. A ratio far
      from 1 means AutoPhysics cannot follow the keys. Misses smaller than
      ``min_arc_error_cm`` are reported without a problem (stumbles and shuffles).

    Without ``frame_end`` the lint runs to the clip's last frame. Without ``contacts`` it
    reads the spans the scene's feet, balls and hands already have (``setup_contacts`` or
    ``set_fulcrum_spans`` set them) and lists them in ``contacts_read_from_scene``.

    The pelvis is a stand-in for the centre of mass; pass ``"Center of mass"`` (the
    UE5 Manny and Quinn rigs' name) if the rig has one. Passing the lint does not mean
    the take reads well.
    """
    timing = _scall("scene_timing")
    if frame_end is None:
        frame_end = int(timing["frames"]) - 1
    read_back = None
    if contacts is None:
        scene = {o.get("name") for o in _scall("objects_list").get("objects", [])}
        wanted = [
            f"{part}_MainPoint_{side}"
            for part in ("foot", "toe", "ball", "hand")
            for side in "lr"
            if f"{part}_MainPoint_{side}" in scene
        ]
        spans = _scall("fulcrum_spans_get", points=wanted)["spans"] if wanted else {}
        contacts = read_back = {name: s for name, s in spans.items() if s}
        if not contacts:
            raise ValueError(
                "No contacts are set on the feet or hands of this scene: pass contacts, or "
                "run setup_contacts first."
            )
    g = timing.get("gravity_per_frame") or GRAVITY_CM_S2 / 900.0
    frames = list(range(frame_start, frame_end + 1))
    tracks = _sample(sorted(set(contacts) | {com_point}), frame_start, frame_end, 1)
    detected = None
    if in_place is None:
        in_place = detected = looks_in_place(tracks, frames, contacts, com_point)
    heels = {}
    if in_place:
        scene = {o.get("name") for o in _scall("objects_list").get("objects", [])}
        heels = heel_stand_ins(contacts, scene)
        extra = sorted(set(heels.values()) - set(tracks))
        if extra:
            tracks.update(_sample(extra, frame_start, frame_end, 1))
    problems = lint_tracks(
        tracks,
        frames,
        contacts,
        com_point,
        g,
        slide_tolerance_cm,
        ballistic_tolerance,
        in_place,
        heels,
        min_arc_error_cm,
    )
    out = {
        "gravity_per_frame_cm": g,
        "clip_frames": timing.get("frames"),
        "problems": [p for p in problems if "why" in p],
        "airborne_phases": [p for p in problems if p["kind"] == "airborne_phase"],
        "passed": not any("why" in p for p in problems),
    }
    if read_back is not None:
        out["contacts_read_from_scene"] = read_back
    if detected is not None:
        out["in_place_detected"] = detected
    return typed(LintTakeResult, out)
