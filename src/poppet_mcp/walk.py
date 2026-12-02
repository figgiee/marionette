"""A walk cycle on the spot, as pose specs sized from a rig's rest pose.

This is the recipe of the hand-run takes on Cascadeur's Cascy sample (2026-12-02) that
passed every hard check with no foot slip and scored level with a sealed agent run, with
one correction (see ``KEYS``: which hip and which shoulder lead). It has the tutorial's size
(ankles about 62 cm apart, hips rising and falling about 3 cm), a back-foot kick, knee give
after the contact, a chest that twists against the pelvis, arms that swing as a pendulum
with the elbow and wrist arriving late and a back swing that reaches behind the hip, and
fingers that close a little as the hand comes forward.

Lengths are Cascy's, scaled by the rig's leg; the arm uses the rig's own arm. Angles and
timing are style and stay as they were. Pure functions: no Cascadeur needed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from poppet_mcp.posing import euler

CASCY_LEG_CM = 83.9  # how high Cascy's hip stands over its ankle: lengths below are per this
CYCLE = 48  # the recipe's own length in frames; other lengths stretch it
# The official tutorial's cycle at 30 fps: a step every 16 frames. The recipe was written at
# 48 while the tutorial's cycle was misread; its keys sit at the same points of the stride.
TUTORIAL_FRAMES = 32
HALF_STRIDE = 28.0 / CASCY_LEG_CM  # of the leg: ankles 62 cm apart on Cascy, feet 26 cm wide
FOOT_X = 13.0 / 9.6  # of the hip's half width: wider than the hips, narrower than rest
ABDUCTION_DEG = 8.0  # upper arm out from the body: a hand that brushes the thigh moves the feet

# Time in the recipe's frames, one row per key of the first step (left foot in front).
# pelvis: sideways sway toward the stance foot, height above the contact height, yaw, roll.
# chest: twist against the pelvis, roll. The stance foot's ankle lift, pitch and toe bend;
# the swing foot's ankle lift, place along the stride (in half strides), pitch and toe bend.
#
# Yaw is positive to the character's left, which brings the RIGHT side forward. With the
# left foot in front the left hip leads (pelvis yaw negative) and the right shoulder leads
# with the right arm (chest twist positive). The hand-run takes E7 to E13 had both signs the
# other way round: the shoulder went back as its arm came forward, and the judge kept
# calling the upper body rigid and the hands hovering.
KEYS = (
    # u, label, sway, dy, yaw, roll, twist, c_roll, stance(lift, pitch, toe), swing(...)
    (0, "contact", 1.5, 0.0, -5, 0, 15, -1.5, (2.78, -30, 0), (5.28, -1.0, 35, 35)),
    (2, "settle", 2.0, -0.2, -5, 1, 19, -2.5, (1.78, -14, 0), (9.28, -29 / 28, 45, 25)),
    (4, "down", 2.5, -0.7, -4, 2, 17, -2.0, (0.0, 0, 0), (15.28, -30 / 28, 60, 15)),
    (8, "mid-swing", 2.75, 0.4, -2, 3, 8, -1.0, (0.0, 0, 0), (20.28, -29 / 28, 70, 0)),
    (12, "passing", 3.0, 1.8, 0, 4, 2, 0.0, (0.0, 0, 0), (10.28, 1 / 28, 20, 0)),
    (18, "up", 2.0, 1.8, 3, 2, -10, 1.5, (2.78, 22, 20), (5.28, 20 / 28, -18, 0)),
)
CONTACT_SPANS = {"foot": (0, 18), "toe": (0, 24)}  # of the stance foot, in recipe frames
PRIORITY = (0, 2)  # the contact and its settle key hold the stance feet through AutoPhysics


@dataclass(frozen=True)
class Dims:
    """What the recipe reads off a rest pose (cm; Y up, facing +Z, left is +X)."""

    pelvis: tuple[float, float, float]
    ankle_y: float
    leg: float  # how high the hip stands over the ankle at rest
    leg_full: float  # thigh + shin: the furthest a foot can be from its hip
    hip: tuple[float, float, float]  # left thigh point, from the pelvis
    shoulder_x: float
    shoulder_dy: float
    upper_arm: float
    forearm: float


# The Cascy sample, as ``dims`` reads its shipped rest pose (data/cascy_rest.json).
CASCY = Dims(
    pelvis=(0.0, 95.63, -5.19),
    ankle_y=11.72,
    leg=83.9,
    leg_full=86.1,
    hip=(9.6, 0.0, 0.0),
    shoulder_x=17.9,
    shoulder_dy=47.2,
    upper_arm=26.4,
    forearm=23.1,
)


def dims(r0: dict[str, Any]) -> Dims:
    """Measure a rest pose: ``{point_name: [x, y, z]}`` in Cascadeur's names (``Rig.r0``)."""

    def p(name: str) -> np.ndarray:
        return np.asarray(r0[name], dtype=float)

    def dist(a: str, b: str) -> float:
        return float(np.linalg.norm(p(a) - p(b)))

    def mid(name: str) -> np.ndarray:
        return (p(name + "_l") + p(name + "_r")) / 2

    pel = p("pelvis_MainPoint")
    hip = mid("thigh_MainPoint") - pel
    ankle_y = float(mid("foot_MainPoint")[1])
    return Dims(
        pelvis=tuple(float(v) for v in pel),
        ankle_y=ankle_y,
        leg=float(mid("thigh_MainPoint")[1]) - ankle_y,
        leg_full=dist("thigh_MainPoint_l", "calf_MainPoint_l")
        + dist("calf_MainPoint_l", "foot_MainPoint_l"),
        hip=(
            abs(float(p("thigh_MainPoint_l")[0] - p("thigh_MainPoint_r")[0])) / 2,
            float(hip[1]),
            float(hip[2]),
        ),
        shoulder_x=abs(float(p("arm_MainPoint_l")[0] - p("arm_MainPoint_r")[0])) / 2,
        shoulder_dy=float(mid("arm_MainPoint")[1] - pel[1]),
        upper_arm=dist("arm_MainPoint_l", "forearm_MainPoint_l"),
        forearm=dist("forearm_MainPoint_l", "hand_MainPoint_l"),
    )


def arm_chain(
    d: Dims, u: float, side: str, shoulder: list[float], swing: float = 1.0
) -> dict[str, Any]:
    """Wrist position, elbow direction and wrist trail at recipe time ``u``.

    The arm hangs from ``shoulder`` (the ``arm_MainPoint`` of this pose, so the hand goes
    where the twisting chest carries it). The right arm is furthest forward one frame after
    the left foot's contact; the left arm half a cycle later. The elbow closes three frames
    after the upper arm turns and the wrist trails, so the arm never moves as one piece; at
    the back the arm is almost straight and the hand ends well behind the hip.
    """
    tt = u if side == "r" else u + CYCLE / 2
    w = 2 * math.pi / CYCLE
    c = math.cos(w * (tt - 1))
    upper = math.radians(35 * swing * c)  # +35 forward, -35 back
    lower = upper + math.radians(29 + 19 * math.cos(w * (tt - 4)))  # elbow 10 back, 48 front
    out = math.radians(ABDUCTION_DEG + 6 * max(0.0, c))
    sign = -1 if side == "r" else 1
    sx, sy, sz = shoulder
    ex = sx + sign * d.upper_arm * math.sin(out)
    ey = sy - d.upper_arm * math.cos(upper) * math.cos(out)
    ez = sz + d.upper_arm * math.sin(upper)
    hand = [
        ex + sign * d.forearm * math.sin(out),
        ey - d.forearm * math.cos(lower),
        ez + d.forearm * math.sin(lower),
    ]
    return {
        "hand": [round(v, 2) for v in hand],
        "elbow": [round(sign * (0.08 + 0.45 * max(0.0, c)), 3), -0.2, -1.0],
        "wrist": round(12 * math.sin(w * (tt - 3)), 2),
    }


def finger_curl(u: float, side: str) -> dict[str, list[float]]:
    """A relaxed hand that closes a little as it swings forward (degrees per segment)."""
    tt = u if side == "r" else u + CYCLE / 2
    c = math.cos(2 * math.pi * (tt - 1) / CYCLE)
    base = [round(20 + 7 * c, 1), round(25 + 7 * c, 1), round(15 + 5 * c, 1)]
    return {
        "index": [round(x - 3, 1) for x in base],
        "middle": base,
        "ring": [round(x + 2, 1) for x in base],
        "pinky": [round(x + 4, 1) for x in base],
        "thumb": [12.0, 8.0, 5.0],
    }


POSITIONS = ("pelvis", "foot_l", "foot_r", "hand_l", "hand_r")


def mirror(pose: dict, cx: float = 0.0) -> dict:
    """The same pose with left and right swapped, about the plane x = ``cx``."""
    out = {}
    for key, v in pose.items():
        side = key[-2:] in ("_l", "_r")
        swapped = key[:-1] + ("r" if key.endswith("_l") else "l") if side else key
        if key.endswith("_rot"):  # body parts: [yaw, pitch, roll]
            out[swapped] = [-v[0], v[1], -v[2]]
        elif key.startswith("hand_rot") or not isinstance(v, list):
            out[swapped] = list(v) if isinstance(v, list) else v
        elif key in POSITIONS:
            out[swapped] = [round(2 * cx - v[0], 2), v[1], v[2]]
        else:  # elbow and knee directions
            out[swapped] = [-v[0], v[1], v[2]]
    return out


def _first_step(d: Dims, frames: int, stride: float, arm_swing: float, solve) -> dict[int, dict]:
    s = d.leg / CASCY_LEG_CM
    half = HALF_STRIDE * d.leg * stride
    foot_x = FOOT_X * d.hip[0]
    cx, _, z0 = d.pelvis
    g = d.ankle_y
    contact_y = g + 2.78 * s + math.sqrt(max(d.leg**2 - half**2, 1.0))
    rows = []
    for u0, label, sway, dy, yaw, roll, twist, c_roll, stance, swing in KEYS:
        frame = round(u0 * frames / CYCLE)
        u = frame * CYCLE / frames  # the time this key really sits at
        world = yaw + twist
        pose = {
            "pelvis": [cx + sway * s, contact_y + dy * s, z0],
            "pelvis_rot": [yaw, 0, roll],
            "stomach_rot": [round(0.4 * twist, 2), -1, 0],
            "chest_rot": [round(0.6 * twist, 2), -2, c_roll],
            # The head keeps facing where the walk goes while the chest turns under it.
            "neck_rot": [round(-0.5 * world, 2), 1.5, 0],
            "head_rot": [round(-0.5 * world, 2), 1.5, 0],
            # The planted foot rides the floor at one steady speed: no slip to find.
            "foot_l": [cx + foot_x, g + stance[0] * s, z0 + half * (1 - u / 12)],
            "foot_rot_l": [0, stance[1], 0],
            "toe_l": stance[2],
            "foot_r": [cx - foot_x, g + swing[0] * s, z0 + half * swing[1]],
            "foot_rot_r": [0, swing[2], 0],
            "toe_r": swing[3],
            "knee_l": [0, 0, 1],
            "knee_r": [0, 0, 1],
        }
        rows.append((frame, u, label, pose))
    # No leg may be asked to reach further than it is long: lower the whole walk if one is.
    limit = 0.995 * d.leg_full
    lower = 0.0
    for _, _, _, pose in rows:
        rot = euler(pose["pelvis_rot"])
        for sign, foot in ((1, "foot_l"), (-1, "foot_r")):
            hip = np.array(pose["pelvis"]) + rot @ np.array([sign * d.hip[0], d.hip[1], d.hip[2]])
            fx, fy, fz = pose[foot]
            flat = math.hypot(hip[0] - fx, hip[2] - fz)
            if flat < limit:
                lower = max(lower, (hip[1] - fy) - math.sqrt(limit**2 - flat**2))
    out = {}
    for frame, u, label, pose in rows:
        pose["pelvis"][1] -= lower
        for key in ("pelvis", "foot_l", "foot_r"):
            pose[key] = [round(float(v), 2) for v in pose[key]]
        px, py, _ = pose["pelvis"]
        shoulders = {
            "l": [cx + d.shoulder_x, py + d.shoulder_dy, z0],
            "r": [cx - d.shoulder_x, py + d.shoulder_dy, z0],
        }
        if solve:
            # Where the twisting, tilting chest really puts each shoulder in this pose.
            hang = {side: [shoulders[side][0], py, z0] for side in "lr"}
            solved = solve({**pose, "hand_l": hang["l"], "hand_r": hang["r"]})
            shoulders = {side: list(solved["arm_MainPoint_" + side]) for side in "lr"}
        for side in "lr":
            arm = arm_chain(d, u, side, shoulders[side], arm_swing)
            pose["hand_" + side] = arm["hand"]
            pose["elbow_" + side] = arm["elbow"]
            pose["hand_rot_" + side] = [0, arm["wrist"], 0]
        out[frame] = {"label": label, "u": u, "pose": pose, "lowered": lower}
    return out


def walk_cycle(
    r0: dict[str, Any] | Dims,
    frames: int = CYCLE,
    stride: float = 1.0,
    arm_swing: float = 1.0,
    solve=None,
) -> dict[str, Any]:
    """One walk cycle on the spot, looping over frames 0 to ``frames``.

    ``r0`` is a rest pose (``Rig.r0``) or ``Dims``. ``stride`` and ``arm_swing`` scale the
    step length and the arm's swing angle (1.0 is the tutorial's size). ``solve`` is the
    pose solver (``pose -> {point_name: [x, y, z]}`` in Cascadeur's names): with it each arm
    hangs from where the chest really carries its shoulder; without it from a shoulder that
    only rises and falls with the pelvis. Returns ``poses`` for ``block_poses``,
    ``contacts`` for ``setup_contacts``, ``priority_frames`` for
    ``set_autophysics_frames`` and ``fingers`` (per key and hand, for ``pose_fingers``'
    ``per_finger``), plus the ``size`` of the walk in cm.
    """
    d = r0 if isinstance(r0, Dims) else dims(r0)
    frames = int(frames)
    if frames < 24 or frames % 2:
        raise ValueError(
            "frames must be even and at least 24 (32 is the tutorial's walk at 30 fps)"
        )
    if not 0.3 <= stride <= 1.6:
        raise ValueError("stride is a share of the tutorial's step: 0.3 to 1.6")
    half_frames = frames // 2
    first = _first_step(d, frames, stride, arm_swing, solve)
    if len(first) != len(KEYS):
        raise ValueError(f"{frames} frames is too short to hold the walk's keys apart")
    cx = d.pelvis[0]

    poses, fingers = [], []
    for frame, key in sorted(first.items()):
        for at_frame, lead, pose in (
            (frame, "L", key["pose"]),
            (frame + half_frames, "R", mirror(key["pose"], cx)),
        ):
            poses.append({"frame": at_frame, "label": f"{key['label']} {lead}", "pose": pose})
            # The left hand does half a cycle later what the right hand does now.
            u = key["u"] + (CYCLE / 2 if lead == "R" else 0)
            for side in "rl":
                curl = finger_curl(u, side)
                fingers.append({"frame": at_frame, "side": side, "per_finger": curl})
    poses.sort(key=lambda p: p["frame"])
    fingers.sort(key=lambda f: f["frame"])
    poses.append(dict(poses[0], frame=frames, label="contact L (loop)"))
    fingers += [dict(f, frame=frames) for f in fingers if f["frame"] == 0]

    def at(u: float) -> int:
        return round(u * frames / CYCLE)

    contacts = {}
    for part, (a, b) in CONTACT_SPANS.items():
        contacts[f"{part}_MainPoint_l"] = [[at(a), at(b)]]
        contacts[f"{part}_MainPoint_r"] = [[at(a) + half_frames, at(b) + half_frames]]
    priority = sorted({at(u) + off for u in PRIORITY for off in (0, half_frames)} | {frames})
    front, back = first[0]["pose"]["foot_l"], first[0]["pose"]["foot_r"]
    heights = [k["pose"]["pelvis"][1] for k in first.values()]
    return {
        "poses": poses,
        "contacts": contacts,
        "priority_frames": priority,
        "fingers": fingers,
        "size": {
            "ankles_apart_cm": round(math.hypot(front[0] - back[0], front[2] - back[2]), 1),
            "step_cm": round(front[2] - back[2], 1),
            "hip_bob_cm": round(max(heights) - min(heights), 1),
            "pelvis_lowered_cm": round(first[0]["lowered"], 2),
        },
    }
