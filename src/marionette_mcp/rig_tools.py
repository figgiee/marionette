"""Hands, feet, fingers, AutoPhysics settings and the full action catalogue.

Cascadeur's contact points (hands, feet, balls of the feet) each carry their own
physics and IK properties: FulcrumPoint (state, collision radius, max speed),
Fixation (pin), FulcrumGroup, AutoPhysicsApply (how much AutoPhysics may move the
point), SecondaryMotion, CompensationMotion, Ragdoll, CollisionPenetrationCleaning,
SeparationOfMotion and AngleConstraints. The Center of mass carries per-frame
AutoPhysics weights. Fingers are box controllers posed by local rotation. The
AutoPhysics modes and the scene's tool settings live in two QML panels.

These tools expose all of it. Everything here was first probed live on a test
tab of Cascadeur 2026.2.3 on 2026-11-11.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

import numpy as np

from marionette_mcp import pass_ledger
from marionette_mcp import pipeline_tools as pt
from marionette_mcp.server import mcp

FINGERS = ("index", "middle", "ring", "pinky")
# Local Z flexes (curls) every finger and the thumb on the UE5 Quinn rig, on both
# hands with the same sign; local Y spreads them. Found by rendering 40-degree
# test rotations on each axis.
FINGER_PRESETS: dict[str, dict[str, Any]] = {
    "flat": {"curl": (0, 0, 0), "thumb": (0, 0, 0), "spread": 0},
    "relaxed": {
        "curl": (12, 18, 10),
        "thumb": (5, 10, 5),
        "spread": 2,
        "per_finger_extra": {"index": -4, "middle": 0, "ring": 4, "pinky": 8},
    },
    "grip_edge": {"curl": (20, 55, 40), "thumb": (10, 20, 10), "spread": 0},
    "brace_flat": {"curl": (-5, 5, 5), "thumb": (0, 5, 0), "spread": 6},
    "fist": {"curl": (75, 95, 65), "thumb": (35, 30, 25), "spread": -3},
    "point": {"curl": (75, 95, 65), "thumb": (35, 30, 25), "spread": 0, "index": (0, 0, 0)},
}


def _load_actions() -> dict:
    return json.loads((pt.DATA_DIR / "cascadeur_actions.json").read_text(encoding="utf-8"))


# ----------------------------------------------------------------------------
# Actions
# ----------------------------------------------------------------------------


@mcp.tool()
def list_actions(contains: str | None = None) -> dict:
    """Cascadeur's menu and toolbar actions (about 220), optionally filtered by substring.

    The catalogue was extracted from the 2026.2.3 install. Highlights: AutoPhysics
    (switch, snap, frozen physics, priority frame), FixFoot (Fulcrum Motion
    Cleaning), Inbetweening (``View.Inbetweening_Run``, motion generation), IK/FK
    and fulcrum keys on the timeline, cycles, ballistic trajectories, mirror,
    collision shapes, ghosts, hide/show selected, video/image binding.
    """
    data = _load_actions()
    actions = data["actions"]
    if contains:
        actions = [a for a in actions if contains.lower() in a.lower()]
    return {
        "count": len(actions),
        "actions": actions,
        "verified_live": data["verified_live"],
        "not_registered_live": data.get("not_registered_live", {}),
        "note": data["source"],
    }


@mcp.tool()
def run_action(
    action_id: str,
    select: list[str] | None = None,
    frames: list[int] | None = None,
    dialog_answers: dict[str, str] | None = None,
    wait_sec: float = 2.0,
) -> dict:
    """Run any Cascadeur action, optionally on a selection and at given frames.

    ``select`` replaces the selection first (actions act on the selection).
    ``frames`` runs the action once per frame with the playhead there (for
    per-frame actions such as ``Timeline.Change to IK key``).
    ``dialog_answers`` maps a dialog title to the button to press if that dialog
    opens (e.g. ``{"Apply AutoPhysics": "Only keys"}``). The reply lists dialogs
    still open and the Cascadeur log lines the action produced, which is how you
    tell whether an unverified action ID did anything.
    """
    offset = pt._log_offset()
    if select is not None:
        pt._scall("selection_set", object_names=select)
    runs = 0
    for frame in frames or [None]:
        if frame is not None:
            pt._scall("viewport_set", frame=int(frame))
        pt._scall("call_action", action_id=action_id)
        runs += 1
        deadline = time.monotonic() + wait_sec
        while dialog_answers and time.monotonic() < deadline:
            open_now = pt._scall("dialogs_list")["dialogs"]
            pressed = False
            for d in open_now:
                if d["title"] in dialog_answers:
                    pt._scall("dialog_answer", title=d["title"], button=dialog_answers[d["title"]])
                    pressed = True
            if pressed:
                break
            time.sleep(0.25)
    time.sleep(min(wait_sec, 1.0))
    raw = pt._log_since(offset)
    # Cascadeur logs "Action manager does not contain id: <id>" for unknown IDs;
    # call_action itself raises nothing.
    unknown = any(f"does not contain id: {action_id}" in line for line in raw)
    lines = [
        line
        for line in raw
        if line.strip()
        and "marionette-mcp" not in line
        and "Cascadeur MCP" not in line
        and "Backtrace" not in line
        and not line.strip().split("#")[0].isdigit()
    ]
    catalogue = _load_actions()
    out = {
        "action": action_id,
        "exists": not unknown,
        "runs": runs,
        "log": lines[-25:],
        "open_dialogs": pt._scall("dialogs_list")["dialogs"],
        "known_good": action_id in catalogue["verified_live"],
    }
    if unknown and action_id in catalogue.get("not_registered_live", {}).get("actions", []):
        out["hint"] = (
            "Cascadeur registers this action only in some UI states (probably while its panel "
            "is open). Do it another way, or ask the user to do this step by hand."
        )
    return out


# ----------------------------------------------------------------------------
# Per-point physics and IK
# ----------------------------------------------------------------------------


@mcp.tool()
def get_point_physics(
    points: list[str], frame: int = 0, behaviours: list[str] | None = None
) -> dict:
    """Physics and IK properties of controller points (hands, feet, balls) at ``frame``.

    Default behaviours: FulcrumPoint, Fixation, ToolFixation, FulcrumGroup,
    AutoPhysicsApply, SecondaryMotion, CompensationMotion, Ragdoll,
    CollisionPenetrationCleaning, SeparationOfMotion, AngleConstraints, and on the
    ``Center of mass`` object, AutoPhysics and CenterOfMass. Each value says whether
    it is a ``setting`` (one value) or ``data`` (animated per frame).
    """
    params: dict[str, Any] = {"object_names": points, "frame": frame}
    if behaviours:
        params["behaviours"] = behaviours
    return pt._scall("behaviours_get", **params)


@mcp.tool()
def set_point_physics(
    points: list[str],
    behaviour: str,
    property: str,
    value: Any,
    frames: list[int] | None = None,
    key_boundaries: bool = True,
) -> dict:
    """Set one physics/IK property on controller points.

    Examples: ``("FulcrumPoint", "collision_radius", 3.0)``,
    ``("Fixation", "fixed", True)`` to pin a point, ``("AutoPhysicsApply",
    "keep_global_translation", 1.0, frames=[12..16])`` so AutoPhysics leaves a
    planted hand where it is, ``("SecondaryMotion", "damping", 20)``.
    Animated (data) properties apply to ``frames`` (default: every frame). They only
    change at keys, so with ``key_boundaries`` the first frame and the frame after
    each run of frames get keys first, keeping the pose.
    """
    if frames and key_boundaries:
        fs = sorted(set(int(f) for f in frames))
        edges = {fs[0]}
        for a, b in zip(fs, fs[1:]):
            if b != a + 1:
                edges.update({a + 1, b})
        edges.add(fs[-1] + 1)
        # No key past the end of the clip: a run that ends on the last frame has no
        # frame after it, and a key there would make the clip one frame longer.
        total = int(pt._scall("scene_timing").get("frames") or 0)
        if total:
            edges = {e for e in edges if e < total}
        # These keys hold the pose that is already there. They are a physics input, not
        # an animation edit, so they must not make the contacts look out of date.
        pt._scall("keys_add", frames=sorted(edges), _ledger_edit=False)
    params: dict[str, Any] = {
        "object_names": points,
        "behaviour": behaviour,
        "property": property,
        "value": value,
    }
    if frames is not None:
        params["frames"] = [int(f) for f in frames]
    out = pt._scall("behaviour_set", _ledger_edit=False, **params)
    # A physics input, not an animation edit: the physics pass must run again, contacts stay.
    pass_ledger.mark(pt.scene_key(), "physics_inputs", {"object_names": params.get("object_names")})
    return out


def _span_frames(spans: list[list[int]]) -> list[int]:
    return sorted({f for a, b in spans for f in range(int(a), int(b) + 1)})


def _scene_names() -> set[str]:
    """Names of the objects in the open scene; empty when they cannot be read."""
    listed = pt._scall("objects_list")
    objects = listed.get("objects") if isinstance(listed, dict) else None
    return {o["name"] for o in objects or [] if o.get("name")}


def _to_rig_names(
    contacts: dict[str, Any], have: set[str] | None = None
) -> tuple[dict[str, Any], dict[str, str]]:
    """Map point names between Cascadeur's and Unreal's spelling, whichever the rig has."""
    from marionette_mcp.posing import UE_NAMES

    if not contacts:
        return contacts, {}
    if have is None:
        have = _scene_names()
    if not have:
        return contacts, {}
    out: dict[str, Any] = {}
    renamed: dict[str, str] = {}
    for name, spans in contacts.items():
        use = name
        if name not in have:
            for stock, ue in UE_NAMES:
                for a, b in ((stock, ue), (ue, stock)):
                    other = name.replace(a, b, 1) if name.startswith(a) else None
                    if other and other in have:
                        use = other
            if use != name:
                renamed[name] = use
        out[use] = spans
    return out, renamed


@mcp.tool()
def setup_contacts(
    contacts: dict[str, list[list[int]]],
    keep_translation: float = 1.0,
    keep_rotation: float | None = None,
    collision_radius: float | None = None,
    max_speed: float | None = None,
) -> dict:
    """Set up hand and foot contacts for AutoPhysics in one call.

    For each point and its frame spans: fulcrum on during the spans (off
    elsewhere), AutoPhysicsApply ``keep_global_translation`` = ``keep_translation``
    during the spans (0 elsewhere) so the solver keeps the contact where you placed
    it, optional ``keep_rotation`` (feet flat on the floor, palms flat on a box),
    and optional fulcrum ``collision_radius``/``max_speed`` (how far and how fast
    the contact may slide). Span edges are keyed first.

    Typical feet: ``{"foot_MainPoint_l": [[0, 11]], "toe_MainPoint_l": [[0, 11]]}``
    (heel and toe together). Hands on a vault box: ``{"hand_MainPoint_l": [[25, 29]]}``.
    After an edit every contact has to be set again. Until the points set since the edit
    include every point that has a contact, ``pass_status`` keeps ``contacts`` missing and
    names the ones left out. Give a point an empty list (``{"hand_MainPoint_l": []}``) when
    it no longer touches anything: that releases it, and it is not asked for again.

    Rigs name the same points differently: Cascadeur's own rigs (the Cascy sample) say
    ``toe_`` and ``forearm_``, Unreal rigs say ``ball_`` and ``lowerarm_``. Either spelling
    is accepted and mapped to the open rig; ``renamed`` in the reply lists what was mapped.
    """
    have = _scene_names() if contacts else set()
    contacts, renamed = _to_rig_names(contacts, have)
    key = pt.scene_key()
    try:
        report = _apply_contacts(
            contacts, keep_translation, keep_rotation, collision_radius, max_speed
        )
    except Exception:
        # The scene may be half changed (span keys added, some fulcrums rewritten) and the
        # contacts step is not recorded. Count it as an edit, so a pass that was complete
        # before this call is not taken as still complete.
        pass_ledger.mark(key, "edited", "setup_contacts failed partway")
        raise
    if renamed:
        report["renamed"] = renamed
    pass_ledger.mark(
        key,
        "contacts",
        {
            "points": sorted(contacts),
            "released": sorted(p for p, spans in contacts.items() if not spans),
            "in_scene": sorted(have) if have else None,
        },
    )
    return report


def _apply_contacts(
    contacts: dict[str, list[list[int]]],
    keep_translation: float,
    keep_rotation: float | None,
    collision_radius: float | None,
    max_speed: float | None,
) -> dict[str, Any]:
    """Send the commands for ``setup_contacts``. None of them counts as an edit: the caller
    records the contacts step, and the physics pass has to be newer than that step."""

    def weight(point: str, prop: str, value: float, frames: list[int], behaviour: str) -> None:
        pt._scall(
            "behaviour_set",
            _ledger_edit=False,
            object_names=[point],
            behaviour=behaviour,
            property=prop,
            value=value,
            frames=frames,
        )

    report: dict[str, Any] = {"fulcrums": pt.apply_fulcrum_spans(contacts, ledger_edit=False)}
    all_frames = None
    for point, spans in contacts.items():
        on = _span_frames(spans)
        if all_frames is None:
            all_frames = pt._scall("scene_timing")["frames"]
        off = [f for f in range(all_frames) if f not in set(on)]
        if on:
            weight(point, "keep_global_translation", keep_translation, on, "AutoPhysicsApply")
        if off:
            weight(point, "keep_global_translation", 0.0, off, "AutoPhysicsApply")
        if not on:
            # An empty span list says the point no longer touches anything. Its fulcrum is
            # off on every frame; a rotation weight left from when it was a contact would
            # still hold it, so that goes to 0 as well.
            if off:
                weight(point, "keep_global_rotation", 0.0, off, "AutoPhysicsApply")
            continue
        if keep_rotation is not None:
            weight(point, "keep_global_rotation", keep_rotation, on, "AutoPhysicsApply")
        for prop, val in (("collision_radius", collision_radius), ("max_speed", max_speed)):
            if val is not None:
                weight(point, prop, val, on, "FulcrumPoint")
    report["readback"] = {
        p: pt._scall(
            "behaviours_get",
            object_names=[p],
            behaviours=["AutoPhysicsApply", "FulcrumPoint"],
            frame=(_span_frames(s) or [0])[0],
        )["objects"][p]
        for p, s in contacts.items()
    }
    return report


@mcp.tool()
def set_autophysics_frames(
    frames: list[int],
    frame_weight: float | None = None,
    rotation_blending: float | None = None,
    vertical_jerk: float | None = None,
    horizontal_jerk: float | None = None,
    priority_frame: bool | None = None,
) -> dict:
    """Per-frame AutoPhysics weights on the rig's Center of mass.

    ``priority_frame`` keeps the pose on that frame (Cascadeur's "Set physics
    priority frame"), ``frame_weight`` raises how strongly the solver respects
    the keyed pose there, ``vertical_jerk``/``horizontal_jerk`` limit sudden
    changes of the centre of mass, ``rotation_blending`` blends physics rotation.
    """
    changes = {
        "frame_weight": frame_weight,
        "rotation_blending": rotation_blending,
        "vertical_jerk": vertical_jerk,
        "horizontal_jerk": horizontal_jerk,
        "priority_frame": priority_frame,
    }
    out = {}
    for prop, val in changes.items():
        if val is not None:
            out[prop] = set_point_physics(
                ["Center of mass"], "AutoPhysics", prop, val, frames=frames
            )["readback"]
    return out


# ----------------------------------------------------------------------------
# Fingers
# ----------------------------------------------------------------------------


def finger_keys(
    side: str,
    preset: str | None = None,
    curl: list[float] | None = None,
    thumb: list[float] | None = None,
    spread: float | None = None,
    per_finger: dict[str, list[float]] | None = None,
) -> dict[str, list[float]]:
    """Local-rotation degrees per finger box controller. Pure function for tests."""
    if side not in ("l", "r"):
        raise ValueError("side must be 'l' or 'r'")
    if preset and preset not in FINGER_PRESETS:
        raise ValueError(f"unknown preset {preset!r}; options: {sorted(FINGER_PRESETS)}")
    base = dict(FINGER_PRESETS[preset]) if preset else {}
    curl = list(curl or base.get("curl", (0, 0, 0)))
    thumb = list(thumb or base.get("thumb", (0, 0, 0)))
    spread = spread if spread is not None else base.get("spread", 0)
    extra = base.get("per_finger_extra", {})
    order = {"index": -1.5, "middle": -0.5, "ring": 0.5, "pinky": 1.5}
    out: dict[str, list[float]] = {}
    for finger in FINGERS:
        segs = (
            list(per_finger.get(finger))
            if per_finger and finger in per_finger
            else list(base.get(finger, curl))
        )
        for i, seg in enumerate(("01", "02", "03")):
            y = spread * order[finger] if seg == "01" else 0.0
            out[f"{finger}_{seg}_Box_{side}"] = [
                0.0,
                float(y),
                float(segs[i] + extra.get(finger, 0)),
            ]
    tseg = list(per_finger.get("thumb")) if per_finger and "thumb" in per_finger else thumb
    for i, seg in enumerate(("01", "02", "03")):
        out[f"thumb_{seg}_Box_{side}"] = [0.0, 0.0, float(tseg[i])]
    return out


def finger_controllers(names: list[str]) -> dict[str, str]:
    """Map this module's finger names to the rig's own finger box controllers.

    The shipped names are Unreal's (``index_01_Box_l``). Cascadeur's own sample Cascy calls
    the same controller ``f_index1_Box_l``, and ``pose_fingers`` keyed nothing on it. A
    controller matches when its name holds the finger, the segment number (``1`` or
    ``01``) and ``_Box_<side>``, with or without a prefix.
    """
    out: dict[str, str] = {}
    for side in "lr":
        for finger in ("thumb", *FINGERS):
            for seg in (1, 2, 3):
                want = re.compile(rf"(?:^|_){finger}_?0?{seg}_Box_{side}$", re.IGNORECASE)
                found = sorted((n for n in names if want.search(n)), key=len)
                if found:
                    out[f"{finger}_0{seg}_Box_{side}"] = found[0]
    return out


def shipped_finger_rest(rig: dict[str, str]) -> str | None:
    """The shipped rest pose that fits a rig's finger naming, or None.

    Unreal-named rigs get ``ue5_quinn``; Cascadeur's own naming (``f_index1_Box_l``, the
    Cascy sample) gets ``cascy`` when that file ships.
    """
    if all(actual == name for name, actual in rig.items()):
        return "ue5_quinn"
    if all(actual.lower().startswith("f_") for actual in rig.values()):
        if (pt.DATA_DIR / "cascy_fingers_rest.json").exists():
            return "cascy"
    return None


def _rig_fingers(wanted: list[str]) -> dict[str, str]:
    """``wanted`` (this module's names) mapped to the open rig's controllers, or an error
    that says what the rig calls its fingers."""
    names = [o["name"] for o in pt._scall("objects_list").get("objects", []) if o.get("name")]
    rig = finger_controllers(names)
    missing = [n for n in wanted if n not in rig]
    if missing:
        boxes = sorted(n for n in names if "_Box_" in n)[:12]
        raise ValueError(
            f"this rig has no finger controller for {', '.join(missing[:6])}"
            f"{' ...' if len(missing) > 6 else ''}. Its box controllers start: "
            f"{', '.join(boxes) or 'none'}. Key them directly with set_controller_rotation, "
            "or name them like index_01_Box_l / f_index1_Box_l."
        )
    return {n: rig[n] for n in wanted}


def _finger_rest(rest_file: str, rig: dict[str, str]) -> dict[str, list[float]]:
    """A saved open hand (shipped name or file path), under the rig's own controller names."""
    path = pt.DATA_DIR / f"{rest_file}_fingers_rest.json"
    data = json.loads((path if path.exists() else Path(rest_file)).read_text(encoding="utf-8"))
    return {rig[n]: q for n, q in data["quaternions"].items() if n in rig}


@mcp.tool()
def pose_fingers(
    side: str,
    frames: list[int],
    preset: str | None = None,
    curl: list[float] | None = None,
    thumb: list[float] | None = None,
    spread: float | None = None,
    per_finger: dict[str, list[float]] | None = None,
    rest_file: str | None = "auto",
    base_frame: int = 0,
) -> dict:
    """Key a hand shape on ``side`` (``"l"``/``"r"``) at ``frames``.

    Presets: ``flat``, ``relaxed``, ``grip_edge`` (wrapping a vault box edge),
    ``brace_flat`` (palm pushing on a surface), ``fist``, ``point``. Or give
    ``curl`` = degrees for the three segments of every finger, ``thumb`` = degrees
    for the thumb's three segments, ``spread`` = degrees between neighbouring
    fingers, and ``per_finger`` = {"index": [a, b, c], ...} overrides.

    Works on rigs that name their finger controllers Unreal's way (``index_01_Box_l``)
    or Cascadeur's (``f_index1_Box_l``, the Cascy sample). Local Z flexes (positive
    closes), local Y spreads.

    Angles are measured from an open rest hand. ``rest_file="auto"`` uses a shipped rest
    pose when one fits the rig's finger names, and otherwise adds the angles to the hand
    as it is on ``base_frame``. That frame must hold the untouched rest hand: once it
    has a ``pose_fingers`` key, later calls stack on top of it. For several keys on such
    a rig, run ``capture_finger_rest`` on the untouched rig once and pass its file as
    ``rest_file``; ``measured_from`` in the reply says which was used.

    A hand left in the rest pose through a whole shot reads as a stiff paddle: give a
    walk or run a relaxed curl, a little tighter as the arm swings forward. The presets
    were tuned on an Unreal mannequin; on Cascy ``relaxed`` is still too open, and
    ``curl=[20, 25, 15], thumb=[12, 8, 5]`` reads as a relaxed hand.
    """
    keys = finger_keys(side, preset, curl, thumb, spread, per_finger)
    rig = _rig_fingers(list(keys))
    if rest_file == "auto":
        rest_file = shipped_finger_rest(rig)
    named = {rig[n]: v for n, v in keys.items()}
    params: dict[str, Any] = {
        "keys": {str(int(f)): named for f in frames},
        "base_frame": base_frame,
    }
    if rest_file:
        params["base_quaternions"] = _finger_rest(rest_file, rig)
    result = pt._scall("local_rotation_keys_set", **params)
    result["controllers"] = len(keys)
    result["measured_from"] = rest_file or f"the hand at frame {base_frame}"
    if not rest_file:
        result["note"] = (
            f"The angles were added to the hand as it is on frame {base_frame}. If that frame "
            "already holds a pose_fingers key, the curl stacks: run capture_finger_rest on the "
            "untouched rig once and pass its file as rest_file to make every key absolute."
        )
    return result


@mcp.tool()
def block_walk_cycle(
    frames: int = 32,
    stride: float = 1.0,
    arm_swing: float = 1.0,
    fingers: bool = True,
    contacts: bool = True,
    rest_file: str | None = None,
    style: str = "heel_strike",
) -> dict:
    """Block a whole walk cycle on the spot in one call, sized to the open rig.

    Keys a looping walk over frames 0 to ``frames`` and clears whatever was keyed before.
    32 is the official tutorial's pace at 30 fps (a step every 16 frames, about 112 steps a
    minute); 48 is a slow stroll and 24 a brisk walk. It is the walk that passed every check
    by hand on Cascadeur's Cascy sample (made at 48 frames): the official tutorial's size
    (ankles about 62 cm apart on Cascy, hips rising and falling about 3 cm), a heel strike
    with a settle key, a back-foot kick, the leading hip and the opposite shoulder turning
    forward, arms that swing from the shoulder with the elbow and wrist arriving late, and
    relaxed fingers that close as the hand comes forward. In-betweens are Bezier. The
    floor moves back under the walk at one steady speed (``size.floor_cm_per_frame``) and
    each foot is placed by the part that touches it: the heel from the strike until the foot
    is flat, then the ball while the heel lifts, then the toe tip. The two frames before
    each contact are keyed too (and the one after it on a slower walk), because Bezier
    in-betweens ease to a stop at the clip's ends and a foot between the last two keys
    falls behind the floor. So there is no slip to clean, and ``fulcrum_motion_cleaning``
    must not be run on it (it stops the gliding feet).

    ``style="tutorial"`` has the official tutorial's foot timing instead of the textbook
    heel strike: the foot lands flat, the back heel stays down until just after the other
    foot lands and its toe leaves about a fifth of a cycle later (measured frame by frame
    on the tutorial's video), so both feet carry the body for a long moment after each step.

    ``stride`` scales the step and ``arm_swing`` the arm's angle (1.0 is the tutorial's).
    With ``contacts`` it also sets the foot and toe contacts and the AutoPhysics priority
    frames that hold the planted feet. ``rest_file`` as in ``block_poses``. Without it the
    rig is measured at frame 0 and, when its bone lengths match a shipped rest (``"cascy"``,
    ``"ue5_quinn"``), that rest is used, so a second run on an animated scene is sized the
    same as the first. A rig that matches none must stand at frame 0, or the call refuses
    and asks for a ``rest_file``. The rig must face +Z in its rest pose.

    Afterwards run the physics pass the reply spells out in ``next_call`` and then
    ``take_audit``. Treat the result as a base: change the
    character of the walk by re-keying single poses with ``block_poses`` on the frames in
    ``key_frames`` (and mirror the change half a cycle later), not by starting over.
    """
    from marionette_mcp import walk

    rig, rest_source = _walk_rest(rest_file)

    def solve(pose: dict) -> dict:
        return {rig.from_rig(name): xyz for name, xyz in rig.solve(pose).items()}

    plan = walk.walk_cycle(rig.r0, frames, stride, arm_swing, solve, style=style)
    pt.block_poses(
        plan["poses"], reset_frames=int(frames) + 1, rest_file=rest_file, interpolation="BEZIER"
    )
    report: dict[str, Any] = {
        "frames": [0, int(frames)],
        "key_frames": {p["frame"]: p["label"] for p in plan["poses"]},
        "size": plan["size"],
        "rest_source": rest_source,
        "interpolation": "BEZIER",
        "style": style,
    }
    if fingers:
        try:
            report["fingers"] = _walk_fingers(plan["fingers"])
        except ValueError as exc:
            report["fingers"] = {"skipped": str(exc)}
    if contacts:
        done = setup_contacts(plan["contacts"])
        set_autophysics_frames(plan["priority_frames"], priority_frame=True)
        report["contacts"] = plan["contacts"]
        missing = (done.get("fulcrums") or {}).get("no_fulcrum_behaviour") or []
        if done.get("renamed"):
            report["contacts_renamed"] = done["renamed"]
        if missing:
            report["warnings"] = [
                f"{', '.join(missing)} has no FulcrumPoint behaviour, so AutoPhysics cannot "
                "hold it on the floor: add one in Cascadeur or expect the physics pass to "
                "move that foot"
            ]
        report["priority_frames"] = plan["priority_frames"]
    # The pass as a call that runs as written (objects and the range are required).
    report["next_call"] = {
        "tool": "physics_pass",
        "arguments": {
            "objects": [
                rig.to_rig(n)
                for n in (
                    "pelvis_MainPoint",
                    "foot_MainPoint_l",
                    "foot_MainPoint_r",
                    "hand_MainPoint_l",
                    "hand_MainPoint_r",
                )
            ],
            "frame_start": 0,
            "frame_end": int(frames),
            "steps": ["autophysics_on", "autophysics_snap", "collision_cleaning"],
        },
    }
    report["next"] = (
        "Run next_call, then take_audit, then render and look."
        if contacts
        else "setup_contacts first, then next_call, take_audit, render and look."
    )
    return report


_WALK_BONES = tuple(
    (a + side, b + side)
    for side in ("_l", "_r")
    for a, b in (
        ("thigh_MainPoint", "calf_MainPoint"),
        ("calf_MainPoint", "foot_MainPoint"),
        ("arm_MainPoint", "forearm_MainPoint"),
        ("forearm_MainPoint", "hand_MainPoint"),
    )
)


def _bone_lengths(r0: dict) -> list[float] | None:
    try:
        return [float(np.linalg.norm(np.subtract(r0[a], r0[b]))) for a, b in _WALK_BONES]
    except KeyError:
        return None


def _walk_rest(rest_file: str | None) -> tuple[Any, str]:
    """The rest pose the walk is sized from.

    Frame 0 of a scene that already has a walk is that walk's contact pose: sizing a second
    walk from it would measure the ankle height off a foot on its heel and the leg off a
    bent knee. Bone lengths do not change with the pose, so a rig whose bones match a
    shipped rest (within 0.5 cm) is sized from that rest whatever frame 0 shows.
    """
    if rest_file:
        return pt._rig(rest_file=rest_file)
    rig, source = pt._rig()
    mine = _bone_lengths(rig.r0)
    if mine:
        for name in ("cascy", "ue5_quinn"):
            shipped, _ = pt._rig(rest_file=name)
            theirs = _bone_lengths(shipped.r0)
            if theirs and max(abs(x - y) for x, y in zip(mine, theirs)) <= 0.5:
                return shipped, f"file:{name} (the open rig's bones match it)"
    left, right = rig.r0.get("foot_MainPoint_l"), rig.r0.get("foot_MainPoint_r")
    if left is not None and right is not None:
        high, along = abs(left[1] - right[1]), abs(left[2] - right[2])
        if high > 1.0 or along > 5.0:
            raise ValueError(
                f"Frame 0 of this scene is not a rest pose (the ankles are {along:.1f} cm "
                f"apart along the floor and {high:.1f} cm apart in height), so the walk "
                "can't be sized from it. Pass rest_file: a rest saved with "
                "get_rig_rest(save_to=...) from a freshly loaded copy of this character."
            )
    return rig, source


def _walk_fingers(per_key: list[dict]) -> dict:
    """Key both hands on every walk key in one call, measured from one open hand."""
    keys: dict[int, dict[str, list[float]]] = {}
    for item in per_key:
        shape = finger_keys(item["side"], per_finger=item["per_finger"])
        keys.setdefault(int(item["frame"]), {}).update(shape)
    rig = _rig_fingers(sorted({name for shape in keys.values() for name in shape}))
    rest = shipped_finger_rest(rig)
    params: dict[str, Any] = {
        "keys": {str(f): {rig[n]: v for n, v in shape.items()} for f, shape in keys.items()},
        "base_frame": 0,
    }
    if rest:
        params["base_quaternions"] = _finger_rest(rest, rig)
    result = pt._scall("local_rotation_keys_set", **params)
    # One call reads the open hand once, so the keys can't stack on each other.
    return {
        "frames": result.get("frames", len(keys)),
        "controllers": len(rig),
        "measured_from": rest or "the hand at frame 0",
    }


@mcp.tool()
def capture_finger_rest(save_to: str, frame: int = 0) -> dict:
    """Save every finger controller's local rotation at ``frame`` as a rest pose for
    pose_fingers. Run it on a freshly loaded, unanimated rig."""
    wanted = [
        f"{f}_{s}_Box_{side}"
        for side in "lr"
        for f in ("thumb", *FINGERS)
        for s in ("01", "02", "03")
    ]
    rig = _rig_fingers(wanted)
    got = pt._scall("local_rotations_get", object_names=list(rig.values()), frame=frame)
    # Saved under this module's names, so one file serves pose_fingers on any naming.
    q = {n: got["quaternions"][rig[n]] for n in wanted if rig[n] in got["quaternions"]}
    Path(save_to).write_text(json.dumps({"quaternions": q}, indent=1), encoding="utf-8")
    return {"saved_to": save_to, "controllers": len(q)}


# ----------------------------------------------------------------------------
# AutoPhysics modes and scene tool settings
# ----------------------------------------------------------------------------


@mcp.tool()
def get_physics_settings(
    panel: str = "physics", group: str | None = None, detail: bool = False
) -> dict:
    """Read Cascadeur's settings panels for this scene.

    ``panel="physics"``: Gravity, Ragdoll, the AutoPhysics modes (Physics corrector,
    Smooth trajectory, Smooth rotation, Compensation motion, Separation of motion,
    Secondary motion, Penetration cleaning, each with its alpha) and every
    sub-setting (ballistics, surface friction, pin forces, jerk weights).
    ``panel="scene"``: FPS, Fulcrum Motion Cleaning, Inbetweening, Interval edit
    mode, Motion Generation, Mirror, Trajectory, Collision cleaning and more.

    The reply is ``settings``: ``{group: {label: value}}``, the names
    ``set_physics_setting`` takes. ``group`` keeps one group (``"AutoPhysics"``).
    ``detail=True`` returns the panel's rows instead, each with its control ``kind``.
    """
    out = pt._scall("settings_panel_get", panel=panel)
    rows = out.get("rows") or []
    if group is not None:
        rows = [r for r in rows if str(r.get("group") or "").lower() == group.lower()]
        if not rows:
            known = sorted({str(r.get("group") or "") for r in out.get("rows") or []})
            raise ValueError(f"no group {group!r} in the {panel} panel; groups: {known}")
    if detail:
        return {**out, "rows": rows}
    return {**{k: v for k, v in out.items() if k != "rows"}, "settings": settings_by_group(rows)}


def settings_by_group(rows: list[dict]) -> dict[str, dict[str, Any]]:
    """Panel rows as ``{group: {label: value}}``. Rows that share a label keep every value."""
    grouped: dict[str, dict[str, Any]] = {}
    repeated: set[tuple[str, str]] = set()
    for row in rows:
        group, label = str(row.get("group") or ""), str(row.get("label"))
        values = grouped.setdefault(group, {})
        if label not in values:
            values[label] = row.get("value")
        elif (group, label) in repeated:
            values[label].append(row.get("value"))
        else:
            values[label] = [values[label], row.get("value")]
            repeated.add((group, label))
    return grouped


@mcp.tool()
def set_physics_setting(
    label: str, value: Any, group: str | None = None, panel: str = "physics"
) -> dict:
    """Change one row of the physics or scene settings panel for this scene.

    ``label`` and optional ``group`` are as listed by get_physics_settings, e.g.
    ``("Secondary motion", False, "AutoPhysics")``, ``("Secondary alpha", 30)``,
    ``("Friction coefficient", 12, "Physics corrector surface")``,
    ``("Mode", "Selected", "Interval edit mode", panel="scene")``.
    The value goes through the panel's own control, so Cascadeur applies it exactly
    as a click would; ``before``/``after`` show the change.
    """
    params: dict[str, Any] = {"panel": panel, "label": label, "value": value}
    if group:
        params["group"] = group
    out = pt._scall("settings_panel_set", **params)
    # A physics input: the physics pass must run again.
    pass_ledger.mark(pt.scene_key(), "physics_inputs", {"setting": label})
    return out
