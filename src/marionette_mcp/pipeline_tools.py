"""Animation pipeline tools: the authoring loop as typed MCP tools.

These wrap the steps an animator repeats on every take: check the link, audit the
rig, block key poses from a spec, pin contacts with fulcrum spans, add obstacles as
collision geometry, run the physics pass with a before/after report, and render a
frame range to stills, an MP4 and a contact sheet without Cascadeur's crashing
video export.

Registered on the same FastMCP instance as ``server.py``.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from marionette_mcp import pass_ledger
from marionette_mcp.posing import Rig
from marionette_mcp.results import PhysicsPassResult, RigAuditResult, typed
from marionette_mcp.server import _call, _connection, ledger_key, mcp

DATA_DIR = Path(__file__).with_name("data")
CASCADEUR_LOG = (
    Path(os.environ.get("LOCALAPPDATA", ""))
    / "Nekki Limited"
    / "Cascadeur"
    / "logs"
    / "cascadeur_log.log"
)
LOGIN_ERROR = re.compile(
    r"invalid or expired JSON Web Token|token (?:has )?expired|unauthori[sz]ed", re.I
)
CONTACT_POINTS_UE = [
    "hand_MainPoint_l",
    "hand_MainPoint_r",
    "foot_MainPoint_l",
    "foot_MainPoint_r",
    "ball_MainPoint_l",
    "ball_MainPoint_r",
]
CONTACT_POINTS_CASCADEUR = [
    "hand_MainPoint_l",
    "hand_MainPoint_r",
    "foot_MainPoint_l",
    "foot_MainPoint_r",
    "toe_MainPoint_l",
    "toe_MainPoint_r",
]

_rig_cache: dict[str, Rig] = {}

# Scene targeting. Brandon opens tabs while agents work, so "the current scene" is
# not a safe target. use_scene() pins a scene by name: data commands are routed
# to it without switching tabs, and commands that act on the visible tab (native
# actions, selection, viewport, renders) refuse to run when another tab is open.
_target_scene: str | None = None
UI_BOUND = {
    "call_action",
    "viewport_set",
    "viewport_screenshot",
    "selection_set",
    "autoposing_drag_start",
}


def is_path(name: str | None) -> bool:
    """A scene named by its file path (``use_scene`` takes a tab name or a path)."""
    return bool(name) and ("/" in name or "\\" in name)


def pin_is_visible(info: dict) -> bool:
    """Whether the visible tab (from ``scene_info``) is the pinned scene."""
    if is_path(_target_scene):
        shown = str(info.get("current_tab_path") or "").replace("\\", "/").lower()
        return shown == _target_scene.replace("\\", "/").lower()
    return (info.get("current_tab") or "").startswith(_target_scene or "")


def _scall(command: str, **params: Any) -> Any:
    if _target_scene:
        if command in UI_BOUND:
            info = _call("scene_info")
            tab = info.get("current_tab") or ""
            if not pin_is_visible(info):
                raise RuntimeError(
                    f"{command} acts on the visible tab, which is {tab!r}, not the pinned scene "
                    f"{_target_scene!r}. Ask the user to switch tabs, or call use_scene(None)."
                )
        else:
            params.setdefault("scene_name", _target_scene)
    return _call(command, **params)


@mcp.tool()
def use_scene(scene_name: str | None) -> dict:
    """Pin every pipeline tool to the open scene (tab) named ``scene_name``.

    ``scene_name`` is the tab's name (exact, or a prefix only one tab has) or the scene
    file's full path. Use the path when two open files share a name: a name then matches
    both and is refused.

    Data tools (keys, fulcrums, rig reads, sampling) then work on that scene even
    when another tab is visible. Tools that drive the visible tab (physics actions,
    obstacles, viewport, renders) refuse to run while a different tab is showing,
    instead of silently editing the wrong scene. ``None`` unpins.
    """
    global _target_scene
    if scene_name is None:
        _target_scene = None
        return {"pinned": None}
    info = _call("scene_info", scene_name=scene_name)
    # Pin the resolved full tab name: a prefix would also match other tabs that
    # share it, and the visible-tab check below would let them through. A path stays a
    # path: it is the only thing that tells two tabs of one name apart.
    _target_scene = scene_name if is_path(scene_name) else info.get("scene_name") or scene_name
    return {
        "pinned": _target_scene,
        "current_tab": info.get("current_tab"),
        "objects": info.get("object_count"),
    }


# ----------------------------------------------------------------------------
# Preflight
# ----------------------------------------------------------------------------


# The oldest Cascadeur this project is checked against (MARIONETTE_MIN_CASCADEUR overrides).
MIN_CASCADEUR = tuple(
    int(n) for n in os.environ.get("MARIONETTE_MIN_CASCADEUR", "2026.3").split(".")
)


def version_tuple(text: str | None) -> tuple[int, ...] | None:
    """``"2026.2.3.0.16863"`` or ``"v2026.3"`` as ``(2026, 2, 3, ...)``; None when unreadable."""
    numbers = re.findall(r"\d+", text or "")
    return tuple(int(n) for n in numbers) if len(numbers) >= 2 else None


PROGRAM_VERSION = re.compile(r"Program version:\s*(\S+)")


def _scan_log(path: Path, max_bytes: int = 400_000) -> dict:
    """Login errors since Cascadeur last started, and the version it logged at that start.

    The log keeps every launch, so only lines after the last ``Program version`` line
    count: an expired token from an earlier session says nothing about this one.
    """
    if not path.exists():
        return {"log_found": False}
    text = path.read_bytes().decode("utf-8", errors="replace")
    starts = list(PROGRAM_VERSION.finditer(text))
    version = starts[-1].group(1) if starts else None
    since = text[starts[-1].start() :] if starts else text[-max_bytes:]
    hits = [line.strip()[:300] for line in since.splitlines() if LOGIN_ERROR.search(line)]
    return {
        "log_found": True,
        "log_path": str(path),
        "program_version": version,
        "login_errors": hits[-3:],
        "login_error_count": len(hits),
    }


@mcp.tool()
def cascadeur_preflight() -> dict:
    """Run before any Cascadeur work: link, scene, runtime version and account state.

    Returns ``ready`` plus a ``problems`` list with the fix for each one. Checks:
    the script server answers; a scene is open; the in-app runtime matches this
    client. ``cascadeur_version`` is the running app's version (else the one Cascadeur
    logged at its last start); one older than 2026.3 is a warning, because two installs
    can sit side by side. Signing in is optional: when the log shows an expired or invalid
    login since Cascadeur started, ``signed_in`` is False and ``warnings`` says which
    features need one (Animation Unbaking and video mocap); everything else works.
    """
    problems: list[str] = []
    warnings: list[str] = []
    report: dict[str, Any] = {}
    connection = _connection()
    report["url"] = connection.url
    try:
        connection.health()
        report["connected"] = True
        report["url"] = connection.url  # the port may have moved with a Cascadeur restart
    except Exception as exc:
        report["connected"] = False
        problems.append(
            "Script server not reachable. In Cascadeur: Window > Python Console, run the "
            "marionette-bootstrap line (or install the autostart add-on). Detail: " + str(exc)
        )
    if report["connected"]:
        try:
            ping = connection.request("ping", {})
            report.update(ping)
            if not ping.get("has_scene"):
                problems.append("No scene is open in Cascadeur. Open or create one.")
            running = version_tuple(ping.get("cascadeur_version"))
            if running and running < MIN_CASCADEUR:
                want = ".".join(str(n) for n in MIN_CASCADEUR)
                warnings.append(
                    f"Cascadeur {ping['cascadeur_version']} is running; this project targets "
                    f"{want} or newer. Close it and start the newer install, or results and "
                    "action IDs may not match."
                )
        except Exception as exc:
            problems.append(f"Runtime ping failed: {exc}")
    log = _scan_log(CASCADEUR_LOG)
    report["log"] = log
    report["cascadeur_version"] = report.get("cascadeur_version") or log.get("program_version")
    report["signed_in"] = not log.get("login_error_count")
    if not report["signed_in"]:
        # Not a blocker: import, posing, physics, renders and export work signed out.
        warnings.append(
            "Cascadeur is signed out (that's fine). Animation Unbaking (unbake_take) and "
            "video mocap need a sign-in and won't work; everything else does."
        )
    report["problems"] = problems
    report["warnings"] = warnings
    report["ready"] = not problems
    return report


# ----------------------------------------------------------------------------
# Rig
# ----------------------------------------------------------------------------


def _expected_joints(expected: str | list[str] | None) -> list[str]:
    if expected is None or expected == "none":
        return []
    if isinstance(expected, list):
        return expected
    path = DATA_DIR / f"{expected}_joints.json"
    if not path.exists():
        options = sorted(
            p.name.removesuffix("_joints.json") for p in DATA_DIR.glob("*_joints.json")
        )
        raise ValueError(f"unknown joint reference {expected!r}; options: {options}")
    return json.loads(path.read_text(encoding="utf-8"))["joints"]


@mcp.tool()
def rig_audit(
    expected_joints: str | list[str] = "ue5_quinn",
    contact_points: list[str] | None = None,
    detail: bool = False,
) -> RigAuditResult:
    """Audit the open scene's rig before posing or exporting.

    Compares joint objects against a reference list (``"ue5_quinn"`` ships with the
    package; pass a list for other skeletons, or ``"none"``), counts objects by type,
    and checks that the hand and foot controllers carry FulcrumPoint behaviours so
    contacts can be pinned. ``passed`` is false when reference joints are missing
    or a contact point lacks its fulcrum behaviour. Extra joints (twist, corrective,
    facial) are counted but do not fail the audit.

    The reply is a summary: the verdict, counts per type, what is missing. ``detail=True``
    adds every extra joint and the object names per type (hundreds of names on a full rig).
    """
    expected = _expected_joints(expected_joints)
    points = contact_points
    if points is None:
        rest = _scall("rig_rest_dump", types=["Point"])
        names = set(rest["points"])
        points = CONTACT_POINTS_UE if "ball_MainPoint_l" in names else CONTACT_POINTS_CASCADEUR
    result = _scall("rig_audit", expected_joints=expected, contact_points=points)
    missing_fulcrum = [
        n
        for n, b in result["contact_point_behaviours"].items()
        if not b or not b.get("FulcrumPoint")
    ]
    result["contact_points_without_fulcrum"] = missing_fulcrum
    result["passed"] = not result["missing_joints"] and not missing_fulcrum
    if "extra_joints" in result:
        result["extra_joint_count"] = len(result["extra_joints"])
    if not detail:
        result.pop("extra_joints", None)
        result.pop("names_by_type", None)
    return typed(RigAuditResult, result)


def _rig(rest_file: str | None = None, refresh: bool = False) -> tuple[Rig, str]:
    """Load the solver's rest pose: from a saved file, else frame 0 of the open scene."""
    if rest_file:
        shipped = DATA_DIR / f"{rest_file}_rest.json"
        path = shipped if shipped.exists() else Path(rest_file)
        data = json.loads(path.read_text(encoding="utf-8"))
        return Rig(data.get("points", data)), f"file:{rest_file}"
    scene = _target_scene or _scall("scene_info").get("scene_name") or "scene"
    if refresh or scene not in _rig_cache:
        rest = _scall("rig_rest_dump", types=["Point", "Limb Direction"], frame=0)
        _rig_cache[scene] = Rig(rest["points"])
    return _rig_cache[scene], f"frame 0 of {scene}"


@mcp.tool()
def get_rig_rest(frame: int = 0, include_joints: bool = False, save_to: str | None = None) -> dict:
    """World positions of the rig's controller points (and joints) at ``frame``.

    The pose solver needs the rig's true rest pose. Capture it once from a freshly
    loaded, unanimated rig with ``save_to`` (a .json path), then pass that file as
    ``rest_file`` to ``block_poses``. Frame 0 of a scene that already has keys is
    not a rest pose. Also reports the ankle and hip heights the solver uses, so
    specs can put soles on the floor.
    """
    types = ["Point", "Limb Direction"] + (["Joint"] if include_joints else [])
    rest = _scall("rig_rest_dump", types=types, frame=frame)
    if save_to:
        Path(save_to).parent.mkdir(parents=True, exist_ok=True)
        Path(save_to).write_text(json.dumps(rest, indent=1), encoding="utf-8")
        rest["saved_to"] = save_to
    try:
        rig = Rig(rest["points"])
        rest["naming"] = rig.naming
        rest["ankle_height"] = rig.ankle_height
        rest["hip_height"] = rig.hip_height
    except ValueError as exc:
        rest["solver_error"] = str(exc)
    return rest


# ----------------------------------------------------------------------------
# Posing
# ----------------------------------------------------------------------------


@mcp.tool()
def set_pose_keys(
    keys: dict[str, dict[str, list[float]]],
    reset_frames: int | None = None,
    interpolation: str | None = "BEZIER",
) -> dict:
    """Key world positions for named controller points: ``{frame: {point: [x, y, z]}}``.

    Writes every value inside one undoable scene modification and sets a key on
    every animation layer at each frame. ``reset_frames`` clears all existing keys
    first and sets the clip length in frames (use it when re-blocking a take from
    scratch): ``reset_frames=49`` is frames 0-48, and the clip is never made shorter
    than the last key. The reply's ``last_frame`` and ``clip_frames`` say what you got.
    A key past the end of the clip grows the clip to that frame first.
    ``interpolation`` sets the in-between type after each key: ``BEZIER`` (smooth,
    the default for blocking into motion), ``LINEAR`` or ``STEP`` (holds, for
    reviewing poses one by one); ``None`` leaves sections as they are.
    """
    params: dict[str, Any] = {"keys": keys}
    if reset_frames:
        params.update(reset=True, frames=int(reset_frames))
    if interpolation:
        params["interpolation"] = interpolation
    return _scall("pose_keys_set", **params)


@mcp.tool()
def set_interpolation(frames: list[int], interpolation: str = "BEZIER") -> dict:
    """Set the in-between type for the sections that start at ``frames``, on every layer.

    Typical use: ``STEP`` while judging key poses one at a time, then ``BEZIER``
    before the physics pass so AutoPhysics works on smooth motion.
    """
    return _scall("interpolation_set", frames=frames, interpolation=interpolation)


WINDOW_HIDDEN = (
    "Cascadeur's window is minimised or not on screen, so there is no viewport to drag in. "
    "Nothing was changed. Ask the user to restore the window (it can sit behind other "
    "windows; it does not have to be in front), or pose this frame with block_poses instead"
)


NO_CONTROLLER_IDS = (
    "Nothing was dragged: {why}. drag_controller reads each point's own controller id from "
    "the scene's saved file, so that a click that lands on a neighbouring controller is "
    "caught before anything moves. Save the scene once with save_scene(project=..., "
    "take=...) and call drag_controller again"
)


def _dialog_in_the_way(dialog: dict) -> str:
    text = " ".join(dialog.get("text") or [])
    return (
        f"A Cascadeur dialog is open and blocks the viewport: {dialog.get('title')!r}"
        + (f" says: {text}" if text else "")
        + f". Buttons: {dialog.get('buttons')}. Nothing was changed. Answer it with "
        "answer_dialog(title, button), then call drag_controller again"
    )


def window_state() -> dict:
    """Cascadeur's window: ``active``, ``exposed``, ``minimized``, and an open ``dialog``."""
    return _call("window_state")


def _autoposing_table(fresh: bool = True) -> tuple[dict[str, dict] | None, str | None]:
    """The working scene's AutoPosing points by name, from its saved file, else ``(None, why)``.

    Each entry: ``tool`` (the controller's id) and ``locked`` (frames it is locked on).
    Cascadeur's API cannot report either, so the scene's file is read. ``fresh`` saves the
    scene first, which lock state needs (it changes with every drag); the controller ids
    never change, so ``fresh=False`` reads the file as it is and works with autosave off.
    """
    from marionette_mcp import autoposing_file, server

    path = ledger_key(_target_scene)
    if not path or not path.lower().endswith(".casc") or not os.path.isfile(path):
        return None, "the scene is not saved to a .casc file yet (save_scene first)"
    if fresh:
        if not server.autosave_enabled():
            return (
                None,
                "autosave is off (MARIONETTE_AUTOSAVE=0), so the file may be behind the scene",
            )
        server._autosave()
    try:
        points = autoposing_file.autoposing_points(path)
    except Exception as exc:
        return None, f"could not read AutoPosing state from {path}: {exc}"
    return autoposing_file.by_name(points, _scall("objects_list")["objects"]), None


@mcp.tool()
def autoposing_locks(frame: int | None = None) -> dict:
    """Which AutoPosing points are locked on ``frame`` (default: the current frame).

    A locked point stays where it is when another controller is dragged; an unlocked one
    is re-posed by the neural net. Out of the box only the two ankles are locked. A drag
    locks the point it dragged on that frame. Read from the scene's saved file (the scene
    is saved first), because Cascadeur's API cannot report locks.
    """
    if frame is None:
        frame = int(_scall("scene_info").get("current_frame", 0))
    table, why = _autoposing_table()
    if table is None:
        return {"frame": int(frame), "locked": None, "why": why}
    return {
        "frame": int(frame),
        "locked": sorted(n for n, e in table.items() if int(frame) in e["locked"]),
        "unlocked": sorted(n for n, e in table.items() if int(frame) not in e["locked"]),
    }


@mcp.tool()
def lock_controllers(points: list[str], frame: int | None = None, locked: bool = True) -> dict:
    """Lock (or unlock) AutoPosing points on ``frame`` so they stay put while others are dragged.

    Use it before ``drag_controller`` to hold part of a pose: lock ``hand_MainPoint_l`` and
    a drag of the right hand becomes a one-arm reach instead of both arms rising.

    Every lock change makes Cascadeur re-predict the points that are still unlocked on
    that frame, so the pose can shift (``moved_cm`` in the reply says by how much): lock
    everything you want kept before you look at the pose. The frame gets a key first.
    Only points whose state differs are toggled, and the result is read back from the file.
    """
    from marionette_mcp.digest import is_main_point

    if frame is not None:
        _scall("frame_set", frame=int(frame), _save=False)
    frame = int(_scall("scene_info").get("current_frame", frame or 0))
    _scall("keys_add", frames=[frame], _ledger_edit=False, _save=False)
    table, why = _autoposing_table()  # saves the scene, key included
    if table is None:
        return {"frame": frame, "changed": [], "why": why}
    unknown = [p for p in points if p not in table]
    if unknown:
        raise ValueError(f"not AutoPosing points: {unknown}; AutoPosing points: {sorted(table)}")
    todo = [p for p in points if (frame in table[p]["locked"]) != bool(locked)]
    watch = [n for n in table if is_main_point(n)]
    before = {n: v[0] for n, v in _sample(watch, frame, frame, 1).items()} if todo else {}
    failed: dict[str, str] = {}
    if todo:
        _scall("viewport_set", mode="AutoPosing", _save=False)
    for name in todo:
        picked = _scall("autoposing_select", tool_id=table[name]["tool"])
        if not picked.get("ok"):
            failed[name] = "its controller could not be selected"
            continue
        _scall("call_action", action_id="AutoPosingTool.SwitchLock", _save=False)
        time.sleep(0.3)
    result: dict[str, Any] = {"frame": frame, "asked": "locked" if locked else "unlocked"}
    if todo:
        table, why = _autoposing_table()
        if table is None:
            return {**result, "changed": [], "why": why}
        for name in todo:
            if name not in failed and (frame in table[name]["locked"]) != bool(locked):
                failed[name] = "the lock did not change"
        after = {n: v[0] for n, v in _sample(watch, frame, frame, 1).items()}
        moved = {n: round(math.dist(after[n], before[n]), 2) for n in watch}
        result["moved_cm"] = {n: d for n, d in sorted(moved.items(), key=lambda kv: -kv[1]) if d}
    result["changed"] = [p for p in todo if p not in failed]
    result["already"] = [p for p in points if p not in todo]
    result["failed"] = failed
    result["locked_now"] = sorted(n for n, e in table.items() if frame in e["locked"])
    return result


@mcp.tool()
def drag_controller(
    point: str,
    to: list[float] | None = None,
    delta: list[float] | None = None,
    frame: int | None = None,
    tolerance_cm: float = 1.5,
    passes: int = 3,
    hold: list[str] | None = None,
    keep_pose: bool = True,
) -> dict:
    """Drag one AutoPosing controller the way an animator does, so the whole body follows.

    This is how to pose with AutoPosing from here: name a main point (``hand_MainPoint_r``,
    ``pelvis_MainPoint``, ``foot_MainPoint_l``, ``head_MainPoint``...) and where it should
    go, either ``to`` (world ``[x, y, z]`` in cm) or ``delta`` (an offset from where it is).
    Cascadeur's neural net then re-poses the rest of the body: reach up and the shoulder,
    chest and spine go with the hand while the feet stay planted. That is what
    ``set_controller_position`` cannot do (it moves the one point and bends one joint).

    The drag is made of mouse events sent to Cascadeur's own window from inside
    Cascadeur. The real cursor and keyboard are not used.

    - It works on the visible tab, on ``frame`` (default: the current frame). The frame gets
      a key first, because a drag only edits a keyed frame. The scene must be saved to a
      file (``save_scene``): the point's own controller id is read from it.
    - The camera turns to a view where the point stands clear of other controllers and the
      move is seen flat on, and is put back afterwards. Nothing is dragged unless the
      click selected exactly the point's own controller (read from the saved scene file);
      a click that lands on a neighbour is tried again from another view.
    - The reply says how far each main point moved (``moved_cm``), whether the body
      followed (``body_followed``) and how far the point ended from the goal (``error_cm``).
      A long move is made in up to ``passes`` drags.
    - Cascadeur can be behind other windows while this runs; the user keeps working in
      whatever app is in front. Only a minimised window stops it (``dragged: false``).
    - What stays put: locked points. Out of the box only the ankles are locked, so a drag
      of one hand lets the net move the other hand too. ``hold`` lists points to lock on
      this frame first (``hold=["hand_MainPoint_l"]`` makes it a one-arm reach). The
      dragged point is locked where it lands, so a pose builds up drag by drag. A point
      that stops short lists the locked points holding it back (``locked_on_frame``).
    - On a frame that already holds a pose AutoPosing would not predict (keys from
      ``block_poses`` or mocap), Cascadeur asks whether to keep it. ``keep_pose=True``
      answers yes: the posed points are locked and only the dragged point and the spine
      adapt. ``keep_pose=False`` lets the body snap to the net's own pose first. The reply
      shows the question and the answer under ``prompt``.

    Pose a body with a few drags, biggest first: pelvis, then feet and hands, then the head.
    Look at a render after, and ``undo`` a drag that went wrong.
    """
    from marionette_mcp import server
    from marionette_mcp.digest import is_main_point

    if (to is None) == (delta is None):
        raise ValueError("give exactly one of to=[x, y, z] or delta=[dx, dy, dz]")
    if frame is not None:
        _scall("frame_set", frame=int(frame), _save=False)
    frame = int(_scall("scene_info").get("current_frame", frame or 0))
    state = window_state()
    if state.get("minimized") or not state.get("exposed", True):
        return {"dragged": False, "why": WINDOW_HIDDEN, "window": state}
    if state.get("dialog"):
        return {"dragged": False, "why": _dialog_in_the_way(state["dialog"]), "window": state}

    names = [o["name"] for o in _scall("objects_list")["objects"] if o.get("name")]
    if point not in names:
        raise ValueError(
            f"unknown point {point!r}; main points: {[n for n in names if is_main_point(n)]}"
        )
    # The point's own controller id comes from the scene's file. Without it a click that
    # lands on a neighbour cannot be told apart (live: a chest drag took the pelvis's
    # controller and "reached" by lifting the whole body), so nothing is dragged blind.
    table, no_table = _autoposing_table(fresh=False)
    if table is None:
        return {"dragged": False, "why": NO_CONTROLLER_IDS.format(why=no_table)}
    own = table.get(point, {}).get("tool")
    if not own:
        return {
            "dragged": False,
            "why": f"{point} has no AutoPosing controller in this scene. AutoPosing points: "
            f"{sorted(table)}",
        }
    watch = [n for n in names if is_main_point(n)] or [point]
    if point not in watch:
        watch.append(point)
    _scall("keys_add", frames=[frame], _ledger_edit=False, _save=False)
    before = {n: v[0] for n, v in _sample(watch, frame, frame, 1).items()}
    goal = list(to) if to is not None else [a + b for a, b in zip(before[point], delta)]
    held = None
    if hold:
        held = lock_controllers([p for p in hold if p != point], frame)
        if held.get("why") or held.get("failed"):
            why = held.get("why") or f"could not lock {held['failed']}"
            return {"dragged": False, "why": f"hold: {why}", "held": held}
    answer = "Yes" if keep_pose else "No"

    drags: list[dict[str, Any]] = []
    prompt = None
    error = math.dist(before[point], goal)
    for _ in range(max(1, int(passes))):
        if error <= tolerance_cm:
            break
        started = _scall(
            "autoposing_drag_start", point=point, target=goal, tool_id=own, on_prompt=answer
        )
        if not started.get("started"):
            why = started.get("why")
            if why == "hidden":
                why = WINDOW_HIDDEN
            elif why == "dialog":
                why = _dialog_in_the_way((started.get("window") or {}).get("dialog") or {})
            drags.append({"started": False, "why": why})
            break
        deadline = time.monotonic() + 15.0
        status: dict[str, Any] = {}
        while time.monotonic() < deadline:
            time.sleep(0.15)
            status = _call("autoposing_drag_status")
            if status.get("done"):
                break
        prompt = status.get("prompt") or prompt
        now = _sample([point], frame, frame, 1)[point][0]
        moved = math.dist(now, before[point]) if not drags else math.dist(now, drags[-1]["at"])
        error = math.dist(now, goal)
        drags.append(
            {
                "started": True,
                "at": now,
                "moved_cm": round(moved, 2),
                "error_cm": round(error, 2),
                "selected": status.get("selected"),
                "clearance_px": status.get("clearance_px"),
                "nearest_controller": status.get("nearest_controller"),
                "in_plane": status.get("in_plane"),
                "camera_distance": status.get("camera_distance"),
                "views_tried": status.get("views_tried"),
                "problem": status.get("error") or (None if status.get("done") else "timed out"),
            }
        )
        if status.get("error") or not status.get("done"):
            break
        if moved < 0.2:
            crowded = ""
            if status.get("clear") is False:
                crowded = (
                    f", or the click landed on {status.get('nearest_controller')}, which was "
                    f"{status.get('clearance_px')} px from {point} on screen"
                )
            drags[-1]["problem"] = (
                "a controller was selected but the point did not move: AutoPosing may be at "
                "its limit for this point with the feet where they are (move the pelvis "
                f"first, or ask for less){crowded}"
            )
            break  # a drag that did nothing will not do better the second time

    after = {n: v[0] for n, v in _sample(watch, frame, frame, 1).items()}
    moved_cm = {n: round(math.dist(after[n], before[n]), 2) for n in watch}
    others = {n: d for n, d in moved_cm.items() if n != point}
    dragged = moved_cm[point] >= 0.2
    result: dict[str, Any] = {
        "dragged": dragged,
        "point": point,
        "frame": frame,
        "goal": [round(x, 2) for x in goal],
        "at": [round(x, 2) for x in after[point]],
        "error_cm": round(math.dist(after[point], goal), 2),
        "reached": math.dist(after[point], goal) <= tolerance_cm,
        "moved_cm": dict(sorted(moved_cm.items(), key=lambda kv: -kv[1])),
        "body_followed": sum(1 for d in others.values() if d >= 0.5) >= 2,
        "controller": own,
        "drags": drags,
    }
    if prompt:
        result["prompt"] = prompt
    if held:
        result["held"] = held.get("locked_now")
    if dragged and pass_ledger.enabled():
        pass_ledger.mark(scene_key(), "edited", "drag_controller")
    saved = False
    if not result["reached"]:
        # A point that stops short is usually held back by locked neighbours: say which.
        now, _ = _autoposing_table()
        saved = now is not None
        locked = sorted(n for n, e in (now or {}).items() if frame in e["locked"] and n != point)
        if locked:
            result["locked_on_frame"] = locked
            result["stopped_short"] = (
                f"{point} ended {result['error_cm']} cm from the goal. Locked points do not "
                "give, and every dragged point is locked where it lands: a point between "
                "two locked ones (a forearm with its hand locked, the chest with pelvis and "
                "feet locked) has almost no room. Unlock what should give with "
                "lock_controllers([...], locked=False), or move the pelvis first"
            )
    if not drags:
        # No pass ran: the point was within tolerance before anything was pressed.
        result["why"] = (
            f"{point} is already {result['error_cm']} cm from the goal, inside tolerance_cm="
            f"{tolerance_cm:g}, so nothing was dragged. Pass a smaller tolerance_cm to move it"
        )
    elif not dragged:
        problems = [
            d.get("problem") or d.get("why") for d in drags if d.get("problem") or d.get("why")
        ]
        result["why"] = (
            problems[-1]
            if problems
            else (
                "the controller was selected but did not move. A drag only edits a keyed frame: "
                "check that this frame has a key on the point's layer, and look at a render to "
                "see whether another controller sits in front of this one from the drag camera"
            )
        )
    if (dragged or prompt or held) and not saved and server.autosave_enabled():
        server._autosave()
    return result


@mcp.tool()
def block_poses(
    poses: list[dict],
    reset_frames: int | None = None,
    rest_file: str | None = None,
    interpolation: str | None = "BEZIER",
    refresh_rig: bool = False,
) -> dict:
    """Block key poses from compact specs and key them on the open rig.

    ``poses`` is a list of ``{"frame": int, "label": str, "pose": {...}}``. The solver
    fills every other body controller, keeping the rig's bone lengths. Units are cm,
    Y up, the character faces +Z at rest, left is +X.

    Pose keys. Required: ``pelvis`` and ``hand_l``, ``hand_r``, ``foot_l``, ``foot_r``
    (world ``[x, y, z]`` of the pelvis, wrists and ankles). Optional, and what makes a
    pose read as alive: ``pelvis_rot``, ``stomach_rot``, ``chest_rot``, ``neck_rot``,
    ``head_rot`` (``[yaw, pitch, roll]`` degrees, each relative to the part below; yaw
    turns left, positive pitch leans forward), ``head_world``, ``clav_l/r``,
    ``elbow_l/r`` and ``knee_l/r`` (direction vectors), ``hand_rot_l/r``,
    ``hand_world_l/r``, ``foot_rot_l/r`` (absolute; negative pitch is toes up) and
    ``toe_l/r`` (toe bend, degrees). A pose with only the required keys is an upright
    torso with hanging arms: read ``cascadeur_guide("posing")`` for what to add, a walk
    cycle in numbers, and how to close a loop.

    The clip grows to the last frame you key, so key exactly the frames you want.

    Block from reference: read the athlete's key frames first, then write one pose
    per key moment (contact, down, passing, up, plant, takeoff, apex, landing).

    ``rest_file`` is a rest pose saved with ``get_rig_rest(save_to=...)``, or
    ``"ue5_quinn"`` or ``"cascy"`` for the shipped rest poses of the UE5 Quinn and
    Cascy samples (Manny-proportioned and other rigs need their own capture). Without
    it the solver reads frame 0 of the open scene, which is only correct while the
    rig is unanimated; the reply's ``rest_source`` says which was used.
    """
    rig, rest_source = _rig(rest_file=rest_file, refresh=refresh_rig)
    keys: dict[str, dict[str, list[float]]] = {}
    labels = {}
    for item in poses:
        frame = int(item["frame"])
        keys[str(frame)] = rig.solve(item["pose"])
        labels[frame] = item.get("label", "")
    result = set_pose_keys(keys, reset_frames=reset_frames, interpolation=interpolation)
    result.update(
        naming=rig.naming, ankle_height=rig.ankle_height, labels=labels, rest_source=rest_source
    )
    return result


# ----------------------------------------------------------------------------
# Contacts and obstacles
# ----------------------------------------------------------------------------


@mcp.tool()
def set_fulcrum_spans(spans: dict[str, list[list[int]]], key_boundaries: bool = True) -> dict:
    """Pin contacts: turn each point's fulcrum on for the given frame spans, off elsewhere.

    ``spans`` maps a controller point to inclusive ``[first, last]`` frame ranges,
    e.g. ``{"foot_MainPoint_l": [[12, 16]], "hand_MainPoint_l": [[25, 29]]}``.
    AutoPhysics then treats those points as fixed supports. The reply reads the
    state back per frame so you can confirm what Cascadeur stored.

    Cascadeur changes fulcrum state only at keys, so with ``key_boundaries`` (the
    default) the tool first adds keys at each span's first frame and the frame
    after its last, keeping the pose at those frames.
    """
    return apply_fulcrum_spans(spans, key_boundaries)


def apply_fulcrum_spans(
    spans: dict[str, list[list[int]]], key_boundaries: bool = True, *, ledger_edit: bool = True
) -> dict:
    """``set_fulcrum_spans`` for callers inside the package.

    ``ledger_edit=False`` is for ``setup_contacts``, which records the ``contacts`` step
    itself. Left as an edit, each of its calls made the one before it look stale, so
    contacts set over two calls never added up (live, 2026-12-08).
    """
    quiet = {} if ledger_edit else {"_ledger_edit": False}
    if key_boundaries:
        # Fulcrum state only changes at keys (verified live 2026-11-11: a 0-12 span
        # was stored as 0-16, up to the next key). Key each span's first frame and
        # the frame after its last, keeping the pose there, so the span holds.
        boundaries = sorted({f for rs in spans.values() for a, b in rs for f in (a, b + 1)})
        _scall("keys_add", frames=boundaries, **quiet)
    result = _scall("fulcrum_spans_set", spans=spans, **quiet)
    requested = {n: sorted(map(list, r)) for n, r in spans.items()}
    mismatched = {
        n: {"requested": requested[n], "stored": result["readback"].get(n)}
        for n in requested
        if n in result.get("readback", {}) and result["readback"][n] != requested[n]
    }
    result["mismatched"] = mismatched
    if mismatched:
        result["warning"] = (
            "Cascadeur stored different spans than requested. Fulcrum state follows keys: "
            "put keys at each span's first and last frame (set_pose_keys or block_poses) "
            "and set the spans again."
        )
    return result


def _box_glb(path: Path, lo, hi, name: str) -> None:
    import struct

    import numpy as np

    lo, hi = np.array(lo, float), np.array(hi, float)
    faces = [
        ((1, 0, 0), [(1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1)]),
        ((-1, 0, 0), [(0, 0, 1), (0, 1, 1), (0, 1, 0), (0, 0, 0)]),
        ((0, 1, 0), [(0, 1, 0), (0, 1, 1), (1, 1, 1), (1, 1, 0)]),
        ((0, -1, 0), [(0, 0, 1), (0, 0, 0), (1, 0, 0), (1, 0, 1)]),
        ((0, 0, 1), [(1, 0, 1), (1, 1, 1), (0, 1, 1), (0, 0, 1)]),
        ((0, 0, -1), [(0, 0, 0), (0, 1, 0), (1, 1, 0), (1, 0, 0)]),
    ]
    pos, nrm, idx = [], [], []
    for n, corners in faces:
        base = len(pos)
        for c in corners:
            pos.append(lo + (hi - lo) * np.array(c))
            nrm.append(n)
        idx += [base, base + 1, base + 2, base, base + 2, base + 3]
    pos = np.array(pos, np.float32)
    nrm = np.array(nrm, np.float32)
    idx = np.array(idx, np.uint16)
    blob = pos.tobytes() + nrm.tobytes() + idx.tobytes()
    blob += b"\0" * (-len(blob) % 4)
    gltf = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "name": name}],
        "meshes": [
            {
                "name": name,
                "primitives": [
                    {"attributes": {"POSITION": 0, "NORMAL": 1}, "indices": 2, "material": 0}
                ],
            }
        ],
        "materials": [
            {
                "name": name,
                "pbrMetallicRoughness": {
                    "baseColorFactor": [0.85, 0.6, 0.45, 1],
                    "metallicFactor": 0,
                    "roughnessFactor": 0.9,
                },
            }
        ],
        "buffers": [{"byteLength": len(blob)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": pos.nbytes, "target": 34962},
            {"buffer": 0, "byteOffset": pos.nbytes, "byteLength": nrm.nbytes, "target": 34962},
            {
                "buffer": 0,
                "byteOffset": pos.nbytes + nrm.nbytes,
                "byteLength": idx.nbytes,
                "target": 34963,
            },
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": 24,
                "type": "VEC3",
                "min": pos.min(0).tolist(),
                "max": pos.max(0).tolist(),
            },
            {"bufferView": 1, "componentType": 5126, "count": 24, "type": "VEC3"},
            {"bufferView": 2, "componentType": 5123, "count": 36, "type": "SCALAR"},
        ],
    }
    js = json.dumps(gltf).encode()
    js += b" " * (-len(js) % 4)
    with path.open("wb") as f:
        f.write(struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(js) + 8 + len(blob)))
        f.write(struct.pack("<I4s", len(js), b"JSON") + js)
        f.write(struct.pack("<I4s", len(blob), b"BIN\0") + blob)


@mcp.tool()
def add_box_obstacle(
    min_cm: list[float],
    max_cm: list[float],
    name: str = "Obstacle",
    make_kinematic_collision: bool = True,
) -> dict:
    """Add a box obstacle (vault box, wall, rail block) to the scene, in cm.

    ``min_cm``/``max_cm`` are opposite corners in world space (Y up). With
    ``make_kinematic_collision`` the new mesh is selected and Cascadeur's
    ``Collision.Add kinematic mesh`` action runs, so AutoPhysics and collision
    cleaning treat it as solid. Cascadeur does not always register that action (it
    was unknown with the Collision panel closed on 2026-12-02); the reply's
    ``kinematic_collision`` says whether it was accepted.
    """
    folder = Path(os.environ.get("LOCALAPPDATA", ".")) / "marionette-mcp" / "obstacles"
    folder.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", name)
    path = folder / f"{safe}.glb"
    _box_glb(path, [v / 100 for v in min_cm], [v / 100 for v in max_cm], safe)
    imported = _scall("glb_import", path=str(path), scale_factor=100.0)["imported"]
    result: dict[str, Any] = {"glb": str(path), "imported": imported}
    if make_kinematic_collision and imported:
        meshes = [o["name"] for o in imported if o.get("type") and "mesh" in o["type"].lower()] or [
            imported[0]["name"]
        ]
        _scall("selection_set", object_names=meshes)
        offset = _log_offset()
        _scall("call_action", action_id="Collision.Add kinematic mesh")
        result["kinematic_collision_requested_for"] = meshes
        time.sleep(0.5)
        if _unknown_since(offset):
            result["kinematic_collision"] = (
                "not added: Cascadeur does not know 'Collision.Add kinematic mesh' right now "
                "(it may register only while the Collision panel is open). The box is in the "
                "scene but is not a collider; tell the user to add it as a kinematic mesh."
            )
        else:
            result["kinematic_collision"] = "requested (check by eye)"
    return result


# ----------------------------------------------------------------------------
# Physics pass
# ----------------------------------------------------------------------------

PHYSICS_ACTIONS = {
    "autophysics_on": "AutoPhysicsTool.Switch Auto Physics",
    "autophysics_snap": "AutoPhysicsTool.Snap to Auto Physics",
    # "FixCollisionsTool.Collision Penetration Cleaning" is in the install's strings but the
    # action manager does not know it: it did nothing from 2026-11-10 to 2026-11-28.
    "collision_cleaning": "View.FixCollisions",
    "autoposing": "AutoPosingTool.AutoPosing",
    "fulcrum_motion_cleaning": "View.FixFoot",
    "fulcrum_motion_cleaning_keep_keys": "View.FixFoot_KeepKeyFrames",
    "freeze_physics": "AutoPhysicsTool.Switch Frozen Auto Physics",
}


def _sample(objects: list[str], start: int, end: int, step: int) -> dict[str, list]:
    data = _scall(
        "motion_sample",
        object_names=objects,
        frame_start=start,
        frame_end=end,
        frame_step=step,
        local=False,
    )
    out: dict[str, list] = {n: [] for n in objects}
    for row in data["frames"]:
        for name in objects:
            out[name].append(row["objects"][name]["position"])
    return out


def _max_delta(a: dict[str, list], b: dict[str, list]) -> dict[str, float]:
    return {n: round(max((math.dist(p, q) for p, q in zip(a[n], b[n])), default=0.0), 3) for n in a}


SNAP_DIALOG = "Apply AutoPhysics"
SNAP_ANSWERS = {"all_frames": "All Frames", "only_keys": "Only keys"}
SOLVER_DONE = "Autophysics core finished"
UNKNOWN_ACTION = "Action manager does not contain id"
# Logged by Snap when AutoPhysics is off: there is no physics result to write.
NO_AUTOPHYSICS = "No working Autophysics"
# The log line each step writes when it actually ran (Cascadeur 2026.2.3).
STEP_EVIDENCE = {
    "autophysics_on": SOLVER_DONE,
    "autophysics_snap": "Snap to autophysics",
    "collision_cleaning": "Collision cleaning completed",
    # Logged as "Fulcrum motion cleaning completed from 0 to 96 frames" (2026-12-03).
    "fulcrum_motion_cleaning": "Fulcrum motion cleaning completed",
    "fulcrum_motion_cleaning_keep_keys": "Fulcrum motion cleaning completed",
}


def _log_offset() -> int:
    return CASCADEUR_LOG.stat().st_size if CASCADEUR_LOG.exists() else 0


def _log_since(offset: int) -> list[str]:
    if not CASCADEUR_LOG.exists():
        return []
    with CASCADEUR_LOG.open("rb") as handle:
        handle.seek(offset)
        return handle.read().decode("utf-8", errors="replace").splitlines()


def _wait_solver(offset: int, timeout: float, quiet_sec: float = 1.5) -> dict:
    """Wait for Cascadeur's log to report the solver finished and then go quiet."""
    deadline = time.monotonic() + timeout
    finished_at = None
    lines: list[str] = []
    while time.monotonic() < deadline:
        lines = _log_since(offset)
        if any(UNKNOWN_ACTION in line for line in lines):
            break
        done = [i for i, line in enumerate(lines) if SOLVER_DONE in line]
        if done:
            if finished_at is None or done[-1] != finished_at[0]:
                finished_at = (done[-1], time.monotonic())
            elif time.monotonic() - finished_at[1] >= quiet_sec:
                break
        time.sleep(0.25)
    statuses = [
        line.split("AutoPhysics status:", 1)[1].strip()
        for line in lines
        if "AutoPhysics status:" in line
    ]
    return {
        "solver_finished": finished_at is not None,
        "solver_runs": sum(SOLVER_DONE in line for line in lines),
        "non_converged": [
            s for s in statuses if "CONVERGENCE" not in s and "USER_SUCCESS" not in s
        ],
    }


def _wait_evidence(
    offset: int, marker: str | None, timeout: float, fail_marker: str | None = None
) -> dict:
    """Wait for ``marker`` in Cascadeur's log, or for the log to go quiet when there is none.

    ``fail_marker`` ends the wait early: the result then carries ``failed`` (the log line).
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        lines = _log_since(offset)
        if marker and any(marker in line for line in lines):
            return {"evidence": next(line for line in lines if marker in line).strip()[-160:]}
        if fail_marker and any(fail_marker in line for line in lines):
            failed = next(line for line in lines if fail_marker in line).strip()[-160:]
            return {"evidence": None, "failed": failed}
        if any(UNKNOWN_ACTION in line for line in lines):
            return {"evidence": None}
        time.sleep(0.25)
    return {"evidence": None}


def _switch_autophysics(timeout: float) -> dict:
    offset = _log_offset()
    _scall("call_action", action_id=PHYSICS_ACTIONS["autophysics_on"], _ledger_edit=False)
    return _wait_solver(offset, timeout) | {"unknown_action": _unknown_since(offset)}


def _unknown_since(offset: int) -> bool:
    return any(UNKNOWN_ACTION in line for line in _log_since(offset))


def _ensure_autophysics_on(timeout: float) -> dict:
    """Leave AutoPhysics on and solved, whatever state it was in.

    The action is a toggle and Cascadeur exposes no state to read. Switching it on logs a
    solve; switching it off logs nothing. So: toggle, and if no solve is logged, it was on
    and is now off, so toggle once more.
    """
    first = _switch_autophysics(timeout)
    if first["solver_finished"] or first["unknown_action"]:
        return first | {"toggles": 1}
    second = _switch_autophysics(timeout)
    out = second | {"toggles": 2}
    if second["solver_finished"]:
        out["note"] = "AutoPhysics was already on: one toggle switched it off, the next back on."
    else:
        out["warning"] = (
            "No AutoPhysics solve was logged after two toggles. The solve may need a longer "
            "timeout_sec. Check the AutoPhysics button in the toolbar, then run the pass again."
        )
    return out


def _answer_snap_dialog(apply_to: str) -> str | None:
    pressed = 0
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and not pressed:
        time.sleep(0.25)
        pressed = _scall("dialog_answer", title=SNAP_DIALOG, button=SNAP_ANSWERS[apply_to])[
            "pressed"
        ]
    return SNAP_ANSWERS[apply_to] if pressed else None


def _snap(apply_to: str, timeout: float) -> dict:
    offset = _log_offset()
    _scall("call_action", action_id=PHYSICS_ACTIONS["autophysics_snap"], _ledger_edit=False)
    entry: dict[str, Any] = {"dialog_answered": _answer_snap_dialog(apply_to)}
    entry.update(_wait_evidence(offset, STEP_EVIDENCE["autophysics_snap"], timeout, NO_AUTOPHYSICS))
    return entry


def _physics_order(entries: list[dict]) -> list[str]:
    """What actually happened, in order: ``on``, ``snap``, ``clean`` (failed steps left out)."""
    seq = []
    for e in entries:
        if e.get("error") or e.get("ran") is False:
            continue
        if e["step"] == "autophysics_on":
            seq.append("on")
        elif e["step"] == "autophysics_snap":
            seq += ["on", "snap"] if e.get("recovered") else ["snap"]
        elif e["step"] == "collision_cleaning":
            seq.append("clean")
    return seq


def _in_order(seq: list[str], wanted: tuple[str, ...] = ("on", "snap", "clean")) -> bool:
    it = iter(seq)
    return all(w in it for w in wanted)


@mcp.tool()
def select_interval(first: int, last: int) -> dict:
    """Select frames ``first``..``last`` on every animation layer of the timeline.

    Interval tools act on this selection: Fulcrum Motion Cleaning, AutoPhysics with
    "Work on interval", Interval edit mode, mirror on interval, cycles.
    """
    return _scall("timeline_select", first=first, last=last)


@mcp.tool()
def list_dialogs() -> dict:
    """Visible Cascadeur dialogs and their button labels (a dialog can block script actions)."""
    return _scall("dialogs_list")


@mcp.tool()
def answer_dialog(title: str, button: str) -> dict:
    """Press ``button`` in the visible dialog titled ``title``. Use list_dialogs first."""
    return _scall("dialog_answer", title=title, button=button)


@mcp.tool()
def physics_pass(
    objects: list[str],
    frame_start: int,
    frame_end: int,
    steps: list[str] | None = None,
    apply_to: str = "all_frames",
    frame_step: int = 1,
    timeout_sec: float = 30.0,
) -> PhysicsPassResult:
    """Run Cascadeur's physics tools and report what they changed.

    ``steps`` run in order from: ``autophysics_on`` (toggle AutoPhysics and its
    green preview), ``autophysics_snap`` (write the physics result into the
    animation), ``collision_cleaning``, ``fulcrum_motion_cleaning`` (Cascadeur's
    FixFoot: removes hand and foot sliding inside fulcrum spans by pinning them to the
    world, so never on a walk in place, whose feet must glide back with the floor),
    ``freeze_physics`` (toggle frozen AutoPhysics) and ``autoposing``. Default:
    ``["autophysics_on", "autophysics_snap", "collision_cleaning"]``, the full pass.

    ``autophysics_on`` leaves AutoPhysics on whatever state it was in (the action is a
    toggle; when no solve is logged it toggles back). If Snap finds AutoPhysics off
    ("No working Autophysics"), the pass switches it on and snaps again, and the step
    says ``recovered``.

    Snap opens Cascadeur's "Apply AutoPhysics" dialog; the tool answers it with
    ``apply_to``: ``all_frames`` (bake every frame, for mocap and final passes) or
    ``only_keys`` (update the existing keys, for blocking).

    Completion comes from Cascadeur's own log ("Autophysics core finished"), not
    from guessing. ``objects`` (up to 32 points) are sampled before and after and
    ``max_change_cm`` says how far physics moved each. A change is not proof of
    quality: render the range and look.
    """
    steps = steps or ["autophysics_on", "autophysics_snap", "collision_cleaning"]
    unknown = [s for s in steps if s not in PHYSICS_ACTIONS]
    if unknown:
        raise ValueError(f"unknown steps {unknown}; options: {sorted(PHYSICS_ACTIONS)}")
    if apply_to not in SNAP_ANSWERS:
        raise ValueError(f"apply_to must be one of {sorted(SNAP_ANSWERS)}")
    before = _sample(objects, frame_start, frame_end, frame_step)
    # Interval tools (Fulcrum Motion Cleaning, AutoPhysics "Work on interval") act on
    # the timeline selection, so select the pass's range on every layer first.
    _scall("timeline_select", first=frame_start, last=frame_end)
    report: dict[str, Any] = {"steps": []}
    for step in steps:
        offset = _log_offset()
        entry: dict[str, Any] = {"step": step, "action": PHYSICS_ACTIONS[step]}
        if step == "autophysics_on":
            entry.update(_ensure_autophysics_on(timeout_sec))
            entry.pop("unknown_action", None)
        elif step == "autophysics_snap":
            snap = _snap(apply_to, min(timeout_sec, 20.0))
            if snap.get("failed"):
                # Snap found nothing to write because AutoPhysics is off: switch it on, let it
                # solve, and snap again.
                on = _ensure_autophysics_on(timeout_sec)
                snap = _snap(apply_to, min(timeout_sec, 20.0)) | {
                    "recovered": f"Snap logged {snap['failed']!r}; switched AutoPhysics on "
                    f"(solver_finished={on['solver_finished']}) and snapped again."
                }
            entry.update(snap)
        else:
            _scall("call_action", action_id=PHYSICS_ACTIONS[step], _ledger_edit=False)
            entry.update(_wait_evidence(offset, STEP_EVIDENCE.get(step), min(timeout_sec, 20.0)))
        lines = _log_since(offset)
        if any(UNKNOWN_ACTION in line for line in lines):
            entry["error"] = f"Cascadeur does not know the action {PHYSICS_ACTIONS[step]!r}"
        expected = STEP_EVIDENCE.get(step)
        if expected:
            entry["ran"] = any(expected in line for line in lines) or bool(
                entry.get("solver_finished") and step == "autophysics_on"
            )
        report["steps"].append(entry)
    after = _sample(objects, frame_start, frame_end, frame_step)
    change = _max_delta(before, after)
    open_dialogs = _scall("dialogs_list")["dialogs"]
    report.update(
        max_change_cm=change,
        changed=any(v > 0.01 for v in change.values()),
        keys_after=len(_scall("keys_report")["key_frames"]),
        open_dialogs=open_dialogs,
    )
    if open_dialogs:
        report["warning"] = "A Cascadeur dialog is still open and may be waiting for input."
    not_run = [e["step"] for e in report["steps"] if e.get("ran") is False or e.get("error")]
    report["steps_not_run"] = not_run
    order_ok = _in_order(_physics_order(report["steps"]))
    clip_frames = int(_scall("scene_timing").get("frames") or 0)
    whole_clip = frame_start <= 0 and (not clip_frames or frame_end >= clip_frames - 1)
    required = ("autophysics_on", "autophysics_snap", "collision_cleaning")
    complete = (
        order_ok and whole_clip and not open_dialogs and not any(s in required for s in not_run)
    )
    report["counts_as_physics_pass"] = complete
    if not complete:
        report["pass_note"] = (
            "Not a full physics pass: it needs autophysics_on, autophysics_snap and "
            "collision_cleaning in that order over the whole clip, each confirmed in "
            "Cascadeur's log, and no open dialog."
        )
    pass_ledger.mark(
        scene_key(),
        "physics",
        {
            "complete": complete,
            "steps": steps,
            "apply_to": apply_to,
            "frames": [frame_start, frame_end],
        },
    )
    stale = stale_contacts_note(scene_key())
    if stale:
        report["contacts_stale"] = stale
    return typed(PhysicsPassResult, report)


def stale_contacts_note(key: str | None) -> str | None:
    """What a physics pass says when the contacts it ran on are not current.

    Live: an agent ran the pass on contacts that were older than its last pose edit, then
    had to set the contacts up again and run the whole pass a second time.
    """
    if not key or not pass_ledger.enabled():
        return None
    why = pass_ledger.status(key).get("missing", {}).get("contacts")
    if not why:
        return None
    return (
        f"The contacts are {why}. This pass ran on them as they were, and it will be out of "
        "date as soon as they are set up again: run setup_contacts, then physics_pass once more."
    )


def scene_key() -> str | None:
    """The scene the pass ledger records against: the pinned scene, else the visible tab."""
    if not pass_ledger.enabled():
        return None
    return ledger_key(_target_scene)


# ----------------------------------------------------------------------------
# Viewport and rendering
# ----------------------------------------------------------------------------

CAMERA_PRESETS = {
    # offset from the followed point, in cm (character faces +Z, left is +X)
    "side_left": (520.0, 15.0, 0.0),
    "side_right": (-520.0, 15.0, 0.0),
    "three_quarter": (330.0, 65.0, 270.0),
    "three_quarter_right": (-330.0, 65.0, 270.0),  # the same view from the other side
    # Looking down about 22 degrees, like the walk tutorial's final playback (the plain one
    # sits at chest height: the judge saw the rows from different heights).
    "three_quarter_right_high": (-330.0, 175.0, 270.0),
    "front": (0.0, 15.0, 520.0),
    "back": (0.0, 40.0, -520.0),
    # The ARPG demo's game camera: pitch -60 degrees, 2000 cm away, 60 degree horizontal
    # field of view in Unreal. Cascadeur's viewport lens is narrower (about 28 degrees
    # vertical against the game's 36), so the camera sits about 2600 cm away along the
    # same 60 degree line to frame the body at the same size. Placed behind the
    # character (-Z); pass camera_distance to change the range.
    "game_topdown": (0.0, 2252.0, -1300.0),
    # A third-person chase camera (Revenant): behind the character, over the right
    # shoulder, eye a little above head height.
    "third_person": (-50.0, 75.0, -380.0),
}


@mcp.tool()
def set_viewport(
    mode: str | None = None,
    camera_position: list[float] | None = None,
    camera_target: list[float] | None = None,
    frame: int | None = None,
) -> dict:
    """Set the active viewport's visualiser mode, camera and current frame.

    ``mode`` is a ``csc.view.ViewportMode`` name: ``View`` (clean, mesh only),
    ``Controller``, ``PointController``, ``Joint``, ``Mesh``, ``AutoPosing``,
    ``Rigging``. Use ``View`` for review renders so controllers don't hide the body.
    """
    params: dict[str, Any] = {}
    if mode:
        params["mode"] = mode
    if camera_position and camera_target:
        params["camera"] = {"position": camera_position, "target": camera_target}
    if frame is not None:
        params["frame"] = frame
    return _scall("viewport_set", **params)


def _wait_file(path: Path, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    last = -1
    while time.monotonic() < deadline:
        if path.exists():
            size = path.stat().st_size
            if size > 1000 and size == last:
                return True
            last = size
        time.sleep(0.1)
    return path.exists()


def _camera_for(preset: str, focus: list[float], distance: float | None) -> dict:
    if preset not in CAMERA_PRESETS:
        raise ValueError(f"unknown camera preset {preset!r}; options: {sorted(CAMERA_PRESETS)}")
    off = CAMERA_PRESETS[preset]
    if distance:
        norm = math.hypot(off[0], off[2]) or 1.0
        off = (off[0] / norm * distance, off[1], off[2] / norm * distance)
    target = [focus[0], focus[1] - 10.0, focus[2]]
    return {"position": [focus[0] + off[0], focus[1] + off[1], focus[2] + off[2]], "target": target}


def make_contact_sheet_file(
    images: list[Path],
    out_path: Path,
    cols: int = 4,
    labels: list[str] | None = None,
    cell_width: int = 480,
) -> Path:
    from PIL import Image, ImageDraw

    opened = [Image.open(p).convert("RGB") for p in images]
    if not opened:
        raise ValueError("no images for the contact sheet")
    w0, h0 = opened[0].size
    cell_h = int(cell_width * h0 / w0)
    rows = math.ceil(len(opened) / cols)
    sheet = Image.new("RGB", (cols * cell_width, rows * cell_h), (20, 20, 20))
    draw = ImageDraw.Draw(sheet)
    for i, img in enumerate(opened):
        x, y = (i % cols) * cell_width, (i // cols) * cell_h
        sheet.paste(img.resize((cell_width, cell_h)), (x, y))
        if labels and i < len(labels) and labels[i]:
            draw.rectangle([x, y, x + 8 * len(labels[i]) + 10, y + 18], fill=(0, 0, 0))
            draw.text((x + 5, y + 3), labels[i], fill=(255, 255, 255))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path)
    return out_path


@mcp.tool()
def make_contact_sheet(
    images: list[str],
    out_path: str,
    cols: int = 4,
    labels: list[str] | None = None,
    cell_width: int = 480,
) -> dict:
    """Tile images into one contact sheet PNG, read left to right, top row first."""
    path = make_contact_sheet_file(
        [Path(p) for p in images], Path(out_path), cols, labels, cell_width
    )
    return {"path": str(path), "count": len(images)}


@mcp.tool()
def render_frames(
    frame_start: int,
    frame_end: int,
    out_dir: str,
    frame_step: int = 1,
    width: int = 1280,
    height: int = 720,
    mode: str = "View",
    camera_preset: str | None = "three_quarter",
    follow_point: str | None = "pelvis_MainPoint",
    track_camera: bool = False,
    camera_distance: float | None = None,
    camera_position: list[float] | None = None,
    camera_target: list[float] | None = None,
    fps: int = 30,
    encode_mp4: bool = True,
    contact_sheet_every: int = 0,
    frame_timeout_sec: float = 15.0,
    clear_selection: bool = True,
) -> dict:
    """Render a frame range to PNG stills, then an MP4 and a contact sheet, outside Cascadeur.

    The safe replacement for Cascadeur's ``play_to_video_file`` (which crashed the
    app from script on 2026.2.3). Each frame is one still render; the client waits
    for each PNG before moving on, then ffmpeg encodes ``<out_dir>/take.mp4`` at
    ``fps`` (use the scene's frame rate for real-time playback).

    Camera: either an explicit ``camera_position``/``camera_target``, or a
    ``camera_preset`` (``side_left``, ``side_right``, ``three_quarter``,
    ``three_quarter_right``, ``three_quarter_right_high``, ``front``, ``back``,
    ``game_topdown``, ``third_person``) placed relative to ``follow_point``. The camera
    stays fixed at the first frame's framing unless ``track_camera`` is set. Fixed framing
    is the honest review shot: the body travels through the frame and feet stay visible.

    ``contact_sheet_every`` > 0 also writes ``sheet.png`` from every Nth frame.
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    frames = list(range(frame_start, frame_end + 1, frame_step))
    focus_track: dict[int, list[float]] = {}
    if not (camera_position and camera_target) and camera_preset and follow_point:
        samples = _sample([follow_point], frame_start, frame_end, frame_step)[follow_point]
        focus_track = dict(zip(frames, samples))
    if clear_selection:  # selected controllers and their gizmo draw even in View mode
        _scall("selection_set", object_names=[])
    _scall("viewport_set", mode=mode)
    written: list[str] = []
    failed: list[int] = []
    for i, frame in enumerate(frames):
        params: dict[str, Any] = {"frame": frame}
        if camera_position and camera_target:
            if i == 0:
                params["camera"] = {"position": camera_position, "target": camera_target}
        elif focus_track and (track_camera or i == 0):
            params["camera"] = _camera_for(camera_preset, focus_track[frame], camera_distance)
        _scall("viewport_set", **params)
        path = out / f"{frame:04d}.png"
        if path.exists():
            path.unlink()
        _scall("viewport_screenshot", path=str(path), width=width, height=height)
        if i == 0:  # the first render after a camera move can show the old view; render it twice
            _wait_file(path, frame_timeout_sec)
            path.unlink(missing_ok=True)
            _scall("viewport_screenshot", path=str(path), width=width, height=height)
        if _wait_file(path, frame_timeout_sec):
            written.append(str(path))
        else:
            failed.append(frame)
    result: dict[str, Any] = {
        "out_dir": str(out),
        "frames_written": len(written),
        "frames_failed": failed,
    }
    if encode_mp4 and written and not failed:
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg:
            mp4 = out / "take.mp4"
            cmd = [
                ffmpeg,
                "-v",
                "error",
                "-y",
                "-framerate",
                str(fps / frame_step),
                "-start_number",
                str(frame_start),
                "-i",
                str(out / "%04d.png"),
                "-vf",
                f"scale={width}:-2",
                "-c:v",
                "libx264",
                "-crf",
                "18",
                "-pix_fmt",
                "yuv420p",
                str(mp4),
            ]
            if frame_step != 1:
                listing = out / "frames.txt"
                listing.write_text(
                    "".join(
                        f"file '{Path(p).name}'\nduration {frame_step / fps}\n" for p in written
                    )
                )
                cmd = [
                    ffmpeg,
                    "-v",
                    "error",
                    "-y",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    str(listing),
                    "-c:v",
                    "libx264",
                    "-crf",
                    "18",
                    "-pix_fmt",
                    "yuv420p",
                    "-r",
                    str(fps),
                    str(mp4),
                ]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            result["mp4"] = str(mp4) if proc.returncode == 0 else None
            if proc.returncode:
                result["mp4_error"] = proc.stderr[-800:]
        else:
            result["mp4_error"] = "ffmpeg not found on PATH"
    if contact_sheet_every and written:
        picks = written[::contact_sheet_every]
        labels = [f"f{Path(p).stem.lstrip('0') or '0'}" for p in picks]
        result["contact_sheet"] = str(
            make_contact_sheet_file([Path(p) for p in picks], out / "sheet.png", 4, labels)
        )
    return result


# Measurement and lint tools build on the helpers above.
from marionette_mcp import (  # noqa: E402,F401
    digest,
    motion_checks,
    pass_tools,
    rig_tools,
    roundtrip_tools,
    take_tools,
)
