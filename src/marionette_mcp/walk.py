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

The feet are placed by what touches the floor. The floor of a walk on the spot moves back
at one speed, like a treadmill's belt; the heel rides it from the heel strike until the
foot is flat, the ball of the foot while the heel lifts, the toe tip for the last moment,
and the ankle is put wherever that leaves it. The first takes keyed the ankle itself on
the belt's line instead: the heel then skated while the foot rolled flat and the ball
skated about 7 cm during the push-off (measured live, 2026-12-02), and the heel hung
2.5 cm over the floor at the strike.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from marionette_mcp.posing import _rx, euler

CASCY_LEG_CM = 83.9  # how high Cascy's hip stands over its ankle: lengths below are per this
CYCLE = 48  # the recipe's own length in frames; other lengths stretch it
# The official tutorial's cycle at 30 fps: a step every 16 frames. The recipe was written at
# 48 while the tutorial's cycle was misread; its keys sit at the same points of the stride.
TUTORIAL_FRAMES = 32
HALF_STRIDE = 28.0 / CASCY_LEG_CM  # of the leg: ankles 62 cm apart on Cascy, feet 26 cm wide
FOOT_X = 13.0 / 9.6  # of the hip's half width: wider than the hips, narrower than rest
ABDUCTION_DEG = 8.0
# The arms reach the end of their swing this long after the heel strike (recipe frames;
# 4 at the tutorial's 32), after the chest, whose twist peaks at the settle key (2), as
# the posing guide asks: hips, then chest, then hands.
ARM_LAG = 6.0
# Upper arm, degrees from hanging: forward at the front of the swing, back at the back.
# Read off the tutorial's stills (2026-12-02): the forward hand a little ahead of the hip
# at about hip height, the back hand a quarter of a leg behind it.
ARM_FORWARD_DEG, ARM_BACK_DEG = 25.0, 35.0
# Elbow bend at the back and at the front of the swing: about 20 and 30 in those stills.
# The hand-run takes bent it 48 at the front, which held the forearm level.
ELBOW_BACK_DEG, ELBOW_FRONT_DEG = (
    20.0,
    30.0,
)  # upper arm out from the body: a hand that brushes the thigh moves the feet

# Time in the recipe's frames, one row per key of the first step (left foot in front).
# pelvis: sideways sway toward the stance foot, height above the contact height, yaw, roll.
# chest: twist against the pelvis, roll. The stance foot's pitch and toe bend: toes up
# (negative pitch) puts its heel on the floor, heel up its ball. The swing foot's ankle
# lift, place along the stride (in half strides), pitch and toe bend; a lift of "ball" or
# "tip" means it is still on the floor at the end of its own stance, on that part.
#
# Yaw is positive to the character's left, which brings the RIGHT side forward. With the
# left foot in front the left hip leads (pelvis yaw negative) and the right shoulder leads
# with the right arm (chest twist positive). The hand-run takes E7 to E13 had both signs the
# other way round: the shoulder went back as its arm came forward, and the judge kept
# calling the upper body rigid and the hands hovering.
KEYS = (
    # u, label, sway, dy, yaw, roll, twist, c_roll, stance(pitch, toe), swing(...)
    (0, "contact", 1.5, 0.0, -5, 0, 15, -1.5, (-30, 0), ("ball", -1.0, 35, 35)),
    (2, "settle", 2.0, -0.2, -5, 1, 19, -2.5, (-14, 0), ("tip", -29 / 28, 45, 25)),
    (4, "down", 2.5, -0.7, -4, 2, 17, -2.0, (0, 0), (15.28, -30 / 28, 60, 15)),
    (8, "mid-swing", 2.75, 0.4, -2, 3, 8, -1.0, (0, 0), (20.28, -29 / 28, 70, 0)),
    (12, "passing", 3.0, 1.8, 0, 4, 2, 0.0, (0, 0), (10.28, 1 / 28, 20, 0)),
    (18, "up", 2.0, 1.8, 3, 2, -10, 1.5, (22, 20), (5.28, 20 / 28, -18, 0)),
)
# How high the pelvis rides at the contact: the height at which the front leg, reaching half
# a stride ahead, is as long as it is at rest, plus this (per Cascy's leg).
CONTACT_RISE = 2.78
# Supports for AutoPhysics, of the stance foot, in recipe frames. The ball's span starts when
# the foot is flat: before that the ball is still coming down.
CONTACT_SPANS = {"foot": (0, 18), "toe": (4, 24)}
# The official tutorial's own timing, measured on every frame of its video (2026-12-02):
# the foot comes down toes low and is flat at once, the heel stays down until three frames
# after the other foot lands (u 27) and the toe leaves at u 34.5, so both feet carry the
# body for about a fifth of the cycle after each landing. The swing is that much shorter,
# so the passing and reach keys come later than in ``KEYS``. Same columns as ``KEYS``; a
# swing foot of "flat" is still on the floor, flat.
TUTORIAL_KEYS = (
    (0, "contact", 1.5, 0.0, -5, 0, 15, -1.5, (0, 0), ("flat", -1.0, 0, 0)),
    (2, "settle", 2.0, -0.4, -5, 1, 18, -2.5, (0, 0), ("flat", -1.0, 0, 0)),
    (4, "down", 2.5, -0.7, -4, 2, 17, -2.0, (0, 0), ("ball", -1.0, 14, 12)),
    (6, "roll", 2.6, -0.4, -3, 2.5, 13, -1.5, (0, 0), ("ball", -1.0, 28, 25)),
    (8, "push-off", 2.75, 0.0, -2, 3, 9, -1.0, (0, 0), ("tip", -1.0, 40, 35)),
    (16, "passing", 3.0, 1.8, 0, 4, 2, 0.0, (0, 0), (10.28, 1 / 28, 20, 0)),
    (20, "reach", 2.0, 1.6, 3, 2, -10, 1.5, (0, 0), (5.28, 20 / 28, -8, 0)),
)
# The ball carries weight until the back foot's toe tip takes over (its push-off key): on
# the tip the ball rises, and a span running on past it failed lint_take live (E20, 7 cm).
TUTORIAL_SPANS = {"foot": (0, 27), "toe": (0, 30)}
STYLES = {
    "heel_strike": (KEYS, CONTACT_SPANS),
    "tutorial": (TUTORIAL_KEYS, TUTORIAL_SPANS),
}
LEAD_IN = (2, 1)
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
    # The foot, as (up, forward) in cm: heel and ball from the ankle, toe tip from the ball.
    heel: tuple[float, float] = (-9.31, -3.12)
    ball: tuple[float, float] = (-8.83, 14.64)
    toe_tip: tuple[float, float] = (0.0, 5.17)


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
    ankle = mid("foot_MainPoint")
    ankle_y = float(ankle[1])

    def offset(name: str, origin: np.ndarray, fallback: tuple[float, float]) -> tuple[float, float]:
        if name + "_l" not in r0 or name + "_r" not in r0:
            return fallback
        v = mid(name) - origin
        return (round(float(v[1]), 3), round(float(v[2]), 3))

    ball = offset("toe_MainPoint", ankle, (-0.75 * ankle_y, 1.25 * ankle_y))
    # A rig without a heel point: under the ankle, a fifth of the foot's length behind it.
    heel = offset("foot_Self0Point", ankle, (ball[0], -0.2 * ball[1]))
    tip = (0.0, 0.35 * ball[1])
    if "toe_MainPoint_l" in r0:
        tip = offset("toe_DirectionPoint", mid("toe_MainPoint"), tip)
    return Dims(
        heel=heel,
        ball=ball,
        toe_tip=tip,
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
    where the twisting chest carries it). The right arm is furthest forward ``ARM_LAG``
    after the left foot's contact, after the chest's twist; the left arm half a cycle later.
    The elbow closes three frames after the upper arm turns and the wrist trails, so the arm
    never moves as one piece; at the back the arm is almost straight and the hand ends well
    behind the hip.
    """
    tt = u if side == "r" else u + CYCLE / 2
    w = 2 * math.pi / CYCLE
    c = math.cos(w * (tt - ARM_LAG))
    mid, half = (ARM_FORWARD_DEG - ARM_BACK_DEG) / 2, (ARM_FORWARD_DEG + ARM_BACK_DEG) / 2
    upper = math.radians(swing * (mid + half * c))
    # The elbow closes three frames after the upper arm turns.
    bend = (ELBOW_FRONT_DEG + ELBOW_BACK_DEG) / 2
    bend += (ELBOW_FRONT_DEG - ELBOW_BACK_DEG) / 2 * math.cos(w * (tt - ARM_LAG - 3))
    lower = upper + math.radians(bend)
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
        "wrist": round(12 * math.sin(w * (tt - ARM_LAG - 2)), 2),
    }


def finger_curl(u: float, side: str) -> dict[str, list[float]]:
    """A relaxed hand that closes a little as it swings forward (degrees per segment)."""
    tt = u if side == "r" else u + CYCLE / 2
    c = math.cos(2 * math.pi * (tt - ARM_LAG) / CYCLE)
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


def ankle_over(d: Dims, part: str | None, pitch: float, toe: float = 0.0) -> tuple[float, float]:
    """Where the ankle is, as (up, forward) from where a flat foot has it, when the foot is
    pitched and ``part`` ("heel", "ball" or "tip") stays where the flat foot has it.

    Toes up over the heel carries the ankle back and a little up; heel up over the ball
    carries it forward and up. The toes bend at the ball, so only the tip feels ``toe``.
    """
    if part in (None, "flat"):
        return (0.0, 0.0)
    turn = _rx(pitch)
    if part == "tip":
        flat = np.array([0.0, d.ball[0] + d.toe_tip[0], d.ball[1] + d.toe_tip[1]])
        turned = turn @ np.array([0.0, *d.ball]) + turn @ _rx(-toe) @ np.array([0.0, *d.toe_tip])
    else:
        flat = np.array([0.0, *(d.heel if part == "heel" else d.ball)])
        turned = turn @ flat
    return (float(flat[1] - turned[1]), float(flat[2] - turned[2]))


def _on(pitch: float) -> str | None:
    """The part of a foot on the floor at this pitch: toes up stands on the heel."""
    return "heel" if pitch < 0 else "ball" if pitch > 0 else None


def floor_step(d: Dims, half: float, keys: tuple = KEYS) -> tuple[float, float]:
    """``(start, step)``: where a flat foot's ankle would be on the floor's line at the
    contact, ahead of the pelvis, and how far the floor travels in one step.

    The ankles are half a stride ahead of and behind the pelvis at the contact, as the pose
    needs them. The front foot stands on its heel there and the back foot on its ball, so
    the floor travels further in a step than the ankles are apart: by the heel's and the
    ball's reach under the pitched foot.
    """
    front = ankle_over(d, _on(keys[0][8][0]), keys[0][8][0])[1]
    back = ankle_over(d, keys[0][9][0], keys[0][9][2], keys[0][9][3])[1]
    return half - front, 2 * half - front + back


def lead_in(d: Dims, frames: int, before: int = 1, keys: tuple = KEYS) -> tuple:
    """A row for ``KEYS`` one frame before the next contact: the pose on the straight way
    from the last key ("up") to that contact.

    Cascadeur's Bezier in-betweens run through the keys as one smooth curve that starts and
    ends at rest: at the clip's first and last key everything eases to a stop. Measured
    live (take E17, 32 frames) with the last keys at 28 and 32, the ball of the pushing-off
    foot fell 1.5 to 2.7 cm behind the floor on frames 29 to 31 while the same frames of
    the other step, mid-clip, stayed within 0.45 cm. A cubic spline through the keys with
    zero speed at both ends reproduces those numbers to 0.1 cm. With a key on the frame
    before the loop's last one there is no in-between left to ease, as there is none after
    frame 0 (the "settle" key follows it closely). Both steps get the key, so they stay
    mirror images.
    """
    u = CYCLE / 2 - before * CYCLE / frames
    last, contact = keys[-1], keys[0]
    k = (u - last[0]) / (CYCLE / 2 - last[0])

    def mix(a: float, b: float) -> float:
        return a + (b - a) * k

    # The next contact is this step's first key mirrored: sway, yaw, roll and twist change
    # sign, the stance foot becomes that contact's back foot and the swing foot lands.
    back, landing = contact[9], contact[8]
    lift = ankle_over(d, _on(landing[0]), landing[0])[0] / (d.leg / CASCY_LEG_CM)
    return (
        u,
        "lead-in",
        mix(last[2], -contact[2]),
        mix(last[3], contact[3]),
        mix(last[4], -contact[4]),
        mix(last[5], -contact[5]),
        mix(last[6], -contact[6]),
        mix(last[7], -contact[7]),
        (mix(last[8][0], back[2]), mix(last[8][1], back[3])),
        (mix(last[9][0], lift), mix(last[9][1], 1.0), mix(last[9][2], landing[0]), 0),
    )


def lead_out(frames: int, keys: tuple = KEYS) -> tuple | None:
    """A row for ``KEYS`` one frame after the contact, on the way to the "settle" key, or
    None when that key is already there (it is at the tutorial's 32 frames).

    The swing foot comes forward fast and the planted foot goes back with the floor, so a
    smooth curve through the contact key carries the heel about 1 cm forward on the frame
    after it lands. A slower walk has such a frame between the contact and the settle key.
    """
    contact, settle = keys[0], keys[1]
    u = CYCLE / frames
    if round(settle[0] * frames / CYCLE) <= 1:
        return None
    k = u / settle[0]

    def mix(a: float, b: float) -> float:
        return a + (b - a) * k

    back = contact[9] if k <= 0.5 else settle[9]
    return (
        u,
        "lead-out",
        *(mix(contact[i], settle[i]) for i in range(2, 8)),
        (mix(contact[8][0], settle[8][0]), mix(contact[8][1], settle[8][1])),
        (back[0], back[1], mix(contact[9][2], settle[9][2]), mix(contact[9][3], settle[9][3])),
    )


def around_the_contact(d: Dims, frames: int, keys: tuple = KEYS) -> list[tuple]:
    """``keys`` with the rows that hold the feet on the frames next to each contact."""
    rows = list(keys)
    taken = {round(row[0] * frames / CYCLE) for row in rows}
    after = lead_out(frames, keys)
    # On a short cycle a key of the recipe may already sit on the frame next to the contact.
    for row in [*(lead_in(d, frames, n, keys) for n in LEAD_IN), *([after] if after else [])]:
        if round(row[0] * frames / CYCLE) not in taken:
            rows.append(row)
            taken.add(round(row[0] * frames / CYCLE))
    return sorted(rows, key=lambda row: row[0])


def _first_step(
    d: Dims, frames: int, stride: float, arm_swing: float, solve, keys: tuple = KEYS
) -> dict[int, dict]:
    s = d.leg / CASCY_LEG_CM
    half = HALF_STRIDE * d.leg * stride
    foot_x = FOOT_X * d.hip[0]
    cx, _, z0 = d.pelvis
    g = d.ankle_y
    contact_y = g + CONTACT_RISE * s + math.sqrt(max(d.leg**2 - half**2, 1.0))
    start, step = floor_step(d, half, keys)
    rows = []
    for u0, label, sway, dy, yaw, roll, twist, c_roll, stance, swing in around_the_contact(
        d, frames, keys
    ):
        frame = round(u0 * frames / CYCLE)
        u = frame * CYCLE / frames  # the time this key really sits at
        world = yaw + twist
        # The stance foot: its heel on the floor while the toes are up, its ball while the
        # heel is up, the whole sole in between. The floor moves back at one steady speed.
        up, fwd = ankle_over(d, _on(stance[0]), stance[0], stance[1])
        planted = [cx + foot_x, g + up, z0 + start - step * u / 24 + fwd]
        if isinstance(swing[0], str):  # the other foot, still on the floor one step on
            up, fwd = ankle_over(d, swing[0], swing[2], swing[3])
            other = [cx - foot_x, g + up, z0 + start - step * (u + 24) / 24 + fwd]
        else:
            other = [cx - foot_x, g + swing[0] * s, z0 + half * swing[1]]
        pose = {
            "pelvis": [cx + sway * s, contact_y + dy * s, z0],
            "pelvis_rot": [yaw, 0, roll],
            "stomach_rot": [round(0.4 * twist, 2), -1, 0],
            "chest_rot": [round(0.6 * twist, 2), -2, c_roll],
            # The head keeps facing where the walk goes while the chest turns under it.
            "neck_rot": [round(-0.5 * world, 2), 1.5, 0],
            "head_rot": [round(-0.5 * world, 2), 1.5, 0],
            "foot_l": planted,
            "foot_rot_l": [0, stance[0], 0],
            "toe_l": stance[1],
            "foot_r": other,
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
    style: str = "heel_strike",
) -> dict[str, Any]:
    """One walk cycle on the spot, looping over frames 0 to ``frames``.

    ``style``: "heel_strike" lands heel first with the toes up and lifts the back foot as
    the front one lands, the textbook walk. "tutorial" has the official tutorial's timing:
    the foot lands flat, the back heel stays down until just after the other foot lands
    and the toe leaves about a fifth of a cycle after it.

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
    if style not in STYLES:
        raise ValueError(f"style must be one of {', '.join(STYLES)}")
    keys, spans = STYLES[style]
    half_frames = frames // 2
    first = _first_step(d, frames, stride, arm_swing, solve, keys)
    if len(first) != len(around_the_contact(d, frames, keys)):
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

    def wrapped(a: int, b: int) -> list[list[int]]:
        # A span that runs past the loop's end goes on from frame 0.
        if b <= frames:
            return [[a, b]]
        return [[0, b - frames], [a, frames]]

    contacts = {}
    for part, (a, b) in spans.items():
        contacts[f"{part}_MainPoint_l"] = wrapped(at(a), at(b))
        contacts[f"{part}_MainPoint_r"] = wrapped(at(a) + half_frames, at(b) + half_frames)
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
            "pelvis_lowered_cm": round(float(first[0]["lowered"]), 2),
            # How far the floor travels in a step, and per frame: the walk's speed.
            "floor_step_cm": round(floor_step(d, HALF_STRIDE * d.leg * stride, keys)[1], 1),
            "floor_cm_per_frame": round(
                floor_step(d, HALF_STRIDE * d.leg * stride, keys)[1] / half_frames, 2
            ),
        },
    }
