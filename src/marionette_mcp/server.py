"""marionette-mcp MCP server — the tool layer for Cascadeur 2026.2+.

Runs as a normal stdio MCP server (``marionette-mcp``) next to any MCP client. Every
tool call is translated into a JSON command and handed to marionette-mcp's in-app runtime
running inside Cascadeur, via Cascadeur's **built-in** MCP script server
(``Scripts -> MCP -> Start script server``, loopback HTTP on port 8765).

There is no Cascadeur-side install: on the first call the connection layer ships
the runtime source (``marionette_mcp/runtime/inapp.py``) into Cascadeur and executes
it as a private module. See ``docs/architecture.md`` for the full story.

Environment:
  MARIONETTE_URL      default http://127.0.0.1:8765
  MARIONETTE_TIMEOUT  default 35 seconds (the script server caps a call at ~30s)
  MARIONETTE_TOOLSETS  default "core"; comma-separated toolsets or "all"
  CASCADEUR_DIR   the Cascadeur install, for search_cascadeur_api (auto-detected)
"""

from __future__ import annotations

import os
import sys
from typing import Annotated, Any

from mcp.server.fastmcp import FastMCP
from pydantic import Field

from marionette_mcp import __version__, pass_ledger
from marionette_mcp.cascadeur_connection import CascadeurConnection
from marionette_mcp.instructions import INSTRUCTIONS
from marionette_mcp.runtime import runtime_version

mcp = FastMCP("marionette-mcp", instructions=INSTRUCTIONS)
# Report the real package version in the MCP handshake when the SDK allows it.
try:  # pragma: no cover - depends on the installed MCP SDK internals
    mcp._mcp_server.version = __version__
except Exception:  # pragma: no cover
    pass
_conn: CascadeurConnection | None = None


def _connection() -> CascadeurConnection:
    global _conn
    if _conn is None:
        _conn = CascadeurConnection(
            timeout=float(os.environ.get("MARIONETTE_TIMEOUT", "35")),
            url=os.environ.get("MARIONETTE_URL") or None,
        )
    return _conn


# Commands that never change a scene. Every other command is followed by an autosave.
READ_ONLY_COMMANDS = frozenset(
    {
        "active_layer_get",
        "behaviours_get",
        "dialogs_list",
        "frame_get",
        "fulcrum_spans_get",
        "keyframes_get",
        "keys_report",
        "layers_list",
        "local_rotations_get",
        "motion_sample",
        "object_attributes_list",
        "object_hierarchy",
        "object_transform_get",
        "objects_list",
        "rig_audit",
        "rig_rest_dump",
        "save_scene",
        "scene_info",
        "scene_timing",
        "schema_get",
        "selection_get",
        "settings_panel_get",
        "telemetry_read",
        "viewport_screenshot",
        "fbx_export",
        "frame_set",
        "viewport_set",
        "dialog_answer",
        # The drag runs on timers after its start command returns: an autosave must not
        # land in the middle of it. drag_controller saves when the drag is over.
        "autoposing_drag_start",
        "autoposing_drag_status",
        "window_state",
        "autoposing_select",
    }
)

# Runs inside Cascadeur: save every open scene to its own file. A scene that has never been
# saved gets a named file in the autosave folder, so closing Cascadeur never asks where to save.
_AUTOSAVE_CODE = """
import csc, os, time
_sm = csc.app.get_application().get_scene_manager()
_dir = {folder!r}
_saved = []
for _i, _s in enumerate(_sm.scenes()):
    _p = _s.get_path_name() or ''
    if not _p.lower().endswith('.casc'):
        try:
            # An empty tab nobody has saved (Cascadeur's start scene) has nothing to lose:
            # saving it would only rename the user's tab and leave a file behind.
            if not len(_s.domain_scene().model_viewer().get_objects()):
                continue
        except Exception:
            pass
        # One folder per day, and the tab's own name in the file name, so an autosave can
        # be found again: marionette-autosave/2026-12-02/unsaved-scene-1-0005.casc
        _tab = ''.join(c.lower() if c.isalnum() else '-' for c in (_s.name() or 'scene'))
        _tab = '-'.join(w for w in _tab.split('-') if w) or 'scene'
        _day = os.path.join(_dir, time.strftime('%Y-%m-%d'))
        os.makedirs(_day, exist_ok=True)
        _base = 'unsaved-' + _tab + time.strftime('-%H%M')
        _p = os.path.join(_day, _base + '.casc')
        _n = 2
        while os.path.exists(_p):
            _p = os.path.join(_day, _base + '-' + str(_n) + '.casc')
            _n += 1
    elif os.path.exists(_p) and not os.access(_p, os.W_OK):
        # A read-only base scene or a stock sample: never overwrite it, and never leave
        # Cascadeur's half-written temp copy next to it.
        continue
    try:
        _s.save(_p)
        _saved.append(_p)
    except Exception as _e:
        _saved.append('FAILED ' + _p + ': ' + str(_e))
result = _saved
"""

_TABS_CODE = """
import csc, json
_app = csc.app.get_application()
_cur = _app.current_scene()
print(json.dumps({
    'visible': _cur.name() if _cur is not None else None,
    'tabs': [[_s.name(), _s.get_path_name() or ''] for _s in _app.get_scene_manager().scenes()],
}))
"""

_SHOW_TAB_CODE = """
import csc
_sm = csc.app.get_application().get_scene_manager()
for _s in _sm.scenes():
    if _s.name() == {name!r}:
        _sm.set_current_scene(_s)
        break
"""

# remove_application_scene crashed Cascadeur 2026.2.3 three times in one night (access
# violation in Qt6Core.dll), for the visible tab and for a hidden one. So tabs are closed
# from a script only when MARIONETTE_CLOSE_TABS=1, one per call, and never the visible one.
_CLOSE_ONE_TAB_CODE = """
import csc, json
_app = csc.app.get_application()
_sm = _app.get_scene_manager()
_cur = _app.current_scene()
_visible = _cur.name() if _cur is not None else None
_done = False
if _visible != {name!r}:
    for _s in list(_sm.scenes()):
        if _s.name() == {name!r}:
            _sm.remove_application_scene(_s)
            _done = True
            break
print(json.dumps({{'closed': _done, 'visible': _visible}}))
"""

ONLY_TAB = (
    "it is the only tab, and closing the tab that is on screen from a script crashes Cascadeur"
)
CLOSING_OFF = (
    "closing tabs from a script is off because it crashed Cascadeur 2026.2.3. Close spare "
    "tabs by hand, or set MARIONETTE_CLOSE_TABS=1 to let scripts close them"
)


def tab_closing_enabled() -> bool:
    return os.environ.get("MARIONETTE_CLOSE_TABS", "0") in ("1", "true", "on")


def _exec_json(code: str) -> dict:
    """Run ``code`` in Cascadeur and read the one JSON line it prints."""
    import json

    out = _connection().request("exec_csc", {"code": code})
    text = (out.get("stdout") or "").strip() if isinstance(out, dict) else ""
    try:
        return json.loads(text.splitlines()[-1]) if text else {}
    except ValueError:
        return {}


def open_tabs() -> dict:
    """``{"visible": name, "tabs": [[name, path], ...]}`` for the open scenes."""
    got = _exec_json(_TABS_CODE)
    return {"visible": got.get("visible"), "tabs": [list(t) for t in got.get("tabs") or []]}


def close_tab(name: str | None = None, path: str | None = None, show: str | None = None) -> dict:
    """Close one tab, found by name or by file, without ever removing the visible tab.

    When the tab is the one on screen, another tab is shown first (``show`` when it is open,
    else the first other tab) and the removal runs as a separate call. The only open tab
    is left alone.
    """
    if not tab_closing_enabled():
        return {"closed": False, "why": CLOSING_OFF}
    state = open_tabs()
    want = os.path.normcase(os.path.abspath(path)) if path else None
    target = None
    for tab, tab_path in state["tabs"]:
        same_file = bool(want and tab_path) and os.path.normcase(os.path.abspath(tab_path)) == want
        if tab == name or same_file:
            target = tab
            break
    if target is None:
        return {"closed": False, "why": "no such tab is open"}
    if state["visible"] == target:
        others = [tab for tab, _ in state["tabs"] if tab != target]
        if not others:
            return {"closed": False, "tab": target, "why": ONLY_TAB}
        shown = show if show in others else others[0]
        _connection().request("exec_csc", {"code": _SHOW_TAB_CODE.format(name=shown)})
    done = _exec_json(_CLOSE_ONE_TAB_CODE.format(name=target))
    result = {"closed": bool(done.get("closed")), "tab": target, "visible": done.get("visible")}
    if not result["closed"]:
        result["why"] = "it is still the visible tab, so it was left open"
    return result


def _autosave_folder() -> str:
    return os.environ.get("MARIONETTE_AUTOSAVE_DIR") or os.path.join(
        os.path.expanduser("~"), "Documents", "Cascadeur", "marionette-autosave"
    )


def autosave_enabled() -> bool:
    return os.environ.get("MARIONETTE_AUTOSAVE", "1") not in ("0", "false", "off")


def _autosave() -> list[str] | None:
    """Save every open scene to its file. Never raises: a failed autosave must not fail the tool."""
    try:
        out = _connection().request(
            "exec_csc", {"code": _AUTOSAVE_CODE.format(folder=_autosave_folder())}
        )
        return out.get("repr") if isinstance(out, dict) else None
    except Exception as exc:  # pragma: no cover - needs a live Cascadeur
        print(f"marionette autosave failed: {exc}", file=sys.stderr)
        return None


def _call(command: str, **params: Any) -> Any:
    """Send one command to the in-app runtime and return its result payload.

    Any command that can change a scene is followed by an autosave of every open
    scene (``MARIONETTE_AUTOSAVE=0`` turns it off), so Cascadeur can be closed at any
    time without a save prompt. A tool that sends several commands in a row passes
    ``_save=False`` on all but the last (each save writes every open tab), and saves
    once itself when it is done.
    """
    ledger_edit = params.pop("_ledger_edit", True)
    save = params.pop("_save", True)
    result = _connection().request(command, params)
    if save and command not in READ_ONLY_COMMANDS and autosave_enabled():
        _autosave()
    if ledger_edit and pass_ledger.enabled() and command in pass_ledger.EDIT_COMMANDS:
        try:
            pass_ledger.mark(ledger_key(params.get("scene_name")), "edited", command)
        except Exception as exc:  # pragma: no cover - the ledger must never fail a tool
            print(f"marionette pass ledger failed: {exc}", file=sys.stderr)
    return result


def _key_from_repr(out: Any) -> str | None:
    raw = out.get("repr") if isinstance(out, dict) else None
    if raw and raw not in ("None", "''"):
        return raw.strip("'\"").replace("\\\\", "/").replace("\\", "/")
    return None


def current_scene_name(scene_name: str | None = None) -> str | None:
    """The pass ledger's key for a tab: its file path, or its name when unsaved.

    ``scene_name`` picks an open tab by name (exact, else unique prefix, as ``use_scene``
    does); ``None`` means the visible tab. Every ledger read and write goes through here,
    so a step recorded against a pinned tab and an edit recorded against the same tab
    while it is visible land on one key. A path keeps two files of the same name in
    different folders apart.
    """
    if scene_name:
        return ledger_key(scene_name)
    key = _key_from_repr(_connection().request("exec_csc", {"code": _SCENE_KEY_CODE}))
    if key:
        return key
    info = _connection().request("scene_info", {})
    return info.get("scene_name") if isinstance(info, dict) else None


def pinned_scene() -> str | None:
    """The tab ``use_scene`` pinned, if any (it lives in pipeline_tools, which imports this)."""
    return pipeline_tools._target_scene


def ledger_key(scene_name: str | None = None) -> str | None:
    """The pass ledger's key for the tab named ``scene_name``, or for the visible tab.

    Every ledger entry must use the same key for the same scene. A tab pinned with
    ``use_scene`` is known by its tab name or file path, while the export gate looks the
    visible tab up by its file path; resolving the name to the path here keeps both on one
    entry (on 2026-12-03 they split, and a finished pass could never be exported).
    """
    if not scene_name:
        return current_scene_name()
    try:
        out = _connection().request("exec_csc", {"code": _SCENE_PATH_CODE.format(name=scene_name)})
        return _key_from_repr(out) or scene_name
    except Exception:  # pragma: no cover - needs a live Cascadeur
        return scene_name


_SCENE_KEY_CODE = """
import csc
_cur = csc.app.get_application().current_scene()
result = (_cur.get_path_name() or _cur.name()) if _cur is not None else None
"""

# A tab by its file path, else its exact name, else a unique prefix of its name.
_SCENE_PATH_CODE = """
import csc
_name = {name!r}
_views = list(csc.app.get_application().get_scene_manager().scenes())
_p = _name.replace(chr(92), "/").lower()
_m = (
    [v for v in _views if (v.get_path_name() or "").replace(chr(92), "/").lower() == _p]
    or [v for v in _views if v.name() == _name]
    or [v for v in _views if v.name().startswith(_name)]
)
result = (_m[0].get_path_name() or _m[0].name()) if len(_m) == 1 else None
"""


# ----------------------------------------------------------------------------
# Diagnostics
# ----------------------------------------------------------------------------


@mcp.tool()
def get_script_server_status() -> dict:
    """Check the marionette-mcp <-> Cascadeur link and report both sides' versions.

    Returns ``connected`` (bool), the loopback ``url``, the script server's
    ``server_version``, the loaded in-app ``runtime_version``, the embedded
    ``python`` version, and ``has_scene``. When the link is down, ``error``
    carries the actionable reason (usually: start the script server in Cascadeur).
    """
    connection = _connection()
    status: dict[str, Any] = {
        "connected": False,
        "url": connection.url,
        "expected_runtime_version": runtime_version(),
    }
    try:
        health = connection.health()
    except Exception as exc:
        status["error"] = str(exc)
        return status
    status["connected"] = True
    status["server_version"] = health.get("version")
    status["queued"] = health.get("queued")
    try:
        status.update(connection.request("ping"))
    except Exception as exc:
        status["ping_error"] = str(exc)
    return status


@mcp.tool()
def run_script(code: str) -> dict:
    """Run raw Python inside Cascadeur and return the script server's raw reply.

    This is the untyped escape hatch and the lowest-level tool: it submits
    ``code`` straight to Cascadeur's built-in script server, which executes it on
    the next ``scene_idle`` event with ``csc``, ``scene`` and ``app`` in scope.
    An expression's value is returned ``repr``-encoded in ``value``.

    Returns the script server's own response dict:
    ``{"ok": bool, "value": str, "messages": [...], "error": str?}``.
    Failures (including Python tracebacks) come back with ``ok: false`` — they
    are raised in-app while the HTTP call still succeeds.

    Cascadeur caps a call at roughly 30 seconds, so keep scripts short. Prefer
    the typed tools; use this for discovery or one-off operations.
    """
    if "play_to_video_file" in code:
        raise ValueError(
            "play_to_video_file crashed Cascadeur 2026.2.3 when called from script; "
            "use render_frames (still per frame, encoded outside Cascadeur)"
        )
    return _connection().run_script(code)


# ----------------------------------------------------------------------------
# Core scene / selection
# ----------------------------------------------------------------------------


@mcp.tool(
    annotations={
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    }
)
def sample_motion(
    object_names: Annotated[list[str], Field(min_length=1, max_length=32)],
    frame_start: Annotated[int, Field(ge=0)],
    frame_end: Annotated[int, Field(ge=0)],
    frame_step: Annotated[int, Field(ge=1)] = 1,
    local: bool = False,
) -> dict:
    """Sample named objects over an inclusive frame range without moving the playhead.

    Returns position, xyzw rotation and scale in native Cascadeur scene units.
    `local=False` reads the evaluated Position/Rotation/Scale channels; true reads
    their Local counterparts. At most 2048 object/frame samples are allowed;
    increase frame_step or request a smaller range for longer animations. Frame
    numbers are returned without inventing an FPS or converting linear units.
    Missing/ambiguous objects and missing position channels are explicit errors;
    unavailable optional rotation/scale channels are reported per object.
    """
    return _call(
        "motion_sample",
        object_names=object_names,
        frame_start=frame_start,
        frame_end=frame_end,
        frame_step=frame_step,
        local=local,
    )


@mcp.tool()
def get_scene_info() -> dict:
    """Get scene summary: name, frame range, current frame, object and layer counts.

    With a scene pinned by ``use_scene`` the summary is of the pinned scene
    (``scene_name``, ``scene_path``); ``current_tab`` and ``current_tab_path`` are the tab
    on screen, which can be another one.
    """
    pin = pinned_scene()
    return _call("scene_info", scene_name=pin) if pin else _call("scene_info")


@mcp.tool()
def get_selection() -> dict:
    """List the currently selected objects/controllers (id, name, type)."""
    return _call("selection_get")


@mcp.tool()
def set_selection(object_names: list[str]) -> dict:
    """Replace the current selection with the given object names.

    Missing names are reported in ``missing``; the change is wrapped in a
    Cascadeur session so it participates in undo.
    """
    return _call("selection_set", object_names=object_names)


@mcp.tool()
def clear_selection() -> dict:
    """Clear the current object selection."""
    return _call("selection_clear")


@mcp.tool()
def list_objects(name_contains: str | None = None) -> dict:
    """List scene objects as ``{id, name, type}``, optionally filtered by substring."""
    return _call("objects_list", name_contains=name_contains)


@mcp.tool()
def get_current_frame() -> dict:
    """Return the playhead frame index."""
    return _call("frame_get")


@mcp.tool()
def set_current_frame(frame: int) -> dict:
    """Move the playhead to ``frame``.

    Readback of ``current_frame`` can lag one drain behind the visual playhead;
    trust the viewport, not the number, immediately after the call.
    """
    return _call("frame_set", frame=frame)


@mcp.tool()
def call_action(action_id: str) -> dict:
    """Invoke any Cascadeur menu/toolbar action by its ID.

    Examples: ``Scene.Undo``, ``File.Save``, ``AutoPosingTool.AutoPosing``,
    ``AutoPhysicsTool.Snap to Auto Physics``. Actions are fire-and-forget: there
    is no completion signal, including for ``run_autophysics()``. Inspect the
    resulting motion and native feedback. Action catalog: https://cascadeur.com/help/category/301
    """
    return _call("call_action", action_id=action_id)


@mcp.tool()
def execute_csc_code(code: str) -> dict:
    """Execute Python in Cascadeur's embedded interpreter (typed escape hatch).

    Runs through marionette-mcp's in-app runtime, so ``csc`` and ``scene`` are available.
    Nothing else is imported for you: ``import json``, ``math`` and the rest yourself.
    Returns ``repr`` (the expression value, or a ``result`` variable your statements
    set) and ``stdout`` (everything printed, last 20 000 characters). Errors come
    back with the in-app traceback. Prefer ``run_script``
    if you want the script server's raw response instead, and wrap mutations in
    ``scene.modify_with_session(...)`` to keep undo working.
    """
    return _call("exec_csc", code=code)


# ----------------------------------------------------------------------------
# Layers and keyframes
# ----------------------------------------------------------------------------


@mcp.tool()
def list_layers() -> dict:
    """List animation layers with their ids, names and keyframe counts."""
    return _call("layers_list")


@mcp.tool()
def get_keyframes(layer_id: str, frame_start: int, frame_end: int) -> dict:
    """Return the keyframe frames on ``layer_id`` inside the inclusive range."""
    return _call("keyframes_get", layer_id=layer_id, frame_start=frame_start, frame_end=frame_end)


@mcp.tool()
def set_controller_position(
    controller_id: str, frame: int, x: float, y: float, z: float, local: bool = False
) -> dict:
    """Set world Position at ``frame`` (creates a key); local=True selects Local Position.

    Point controllers expose Position rather than Local Position. The default
    matches the documented world-space behavior; use local=True for a joint's
    local coordinates when that channel exists.
    """
    return _call(
        "keyframe_set",
        controller_id=controller_id,
        frame=frame,
        transform={"position": [x, y, z]},
        local=local,
    )


@mcp.tool()
def set_controller_rotation(
    controller_id: str, frame: int, qx: float, qy: float, qz: float, qw: float
) -> dict:
    """Set a controller's rotation as a quaternion ``(x, y, z, w)`` at ``frame``."""
    return _call(
        "keyframe_set",
        controller_id=controller_id,
        frame=frame,
        transform={"rotation": [qx, qy, qz, qw]},
    )


@mcp.tool()
def set_controller_scale(
    controller_id: str,
    frame: int,
    sx: float,
    sy: float,
    sz: float,
    local: bool = True,
) -> dict:
    """Set a controller's scale at ``frame`` (useful for stretchy IK targets)."""
    return _call(
        "controller_scale_set",
        controller_id=controller_id,
        frame=frame,
        scale=[sx, sy, sz],
        local=local,
    )


@mcp.tool()
def add_keyframe(layer_id: str, frame: int) -> dict:
    """Add a keyframe on ``layer_id`` at ``frame`` using fixed interpolation."""
    return _call("keyframe_add", layer_id=layer_id, frame=frame)


@mcp.tool()
def remove_keyframe(layer_id: str, frame: int) -> dict:
    """Remove the keyframe at ``frame`` on ``layer_id``."""
    return _call("keyframe_remove", layer_id=layer_id, frame=frame)


@mcp.tool()
def bake_range(layer_id: str, frame_start: int, frame_end: int) -> dict:
    """Bake per-frame keys across an inclusive range on ``layer_id``.

    Converts interpolated motion into discrete keys — use after procedurally
    modifying an interval, before exporting.
    """
    return _call("bake_range", layer_id=layer_id, frame_start=frame_start, frame_end=frame_end)


# ----------------------------------------------------------------------------
# Telemetry
# ----------------------------------------------------------------------------


@mcp.tool()
def read_telemetry(controller_ids: list[str], frames: list[int], local: bool = True) -> dict:
    """Read position + rotation of controllers at specific frames.

    The feedback half of the AutoPosing/AutoPhysics loop: read what the solver
    produced, then correct drift or timing. ``local`` reads parent-relative values;
    point controllers have no local channel, so they fall back to world values and
    ``spaces`` says which each object used. Units: cm.
    """
    return _call("telemetry_read", controller_ids=controller_ids, frames=frames, local=local)


@mcp.tool()
def read_telemetry_range(
    controller_ids: list[str],
    frame_start: int,
    frame_end: int,
    step: int = 1,
    local: bool = True,
) -> dict:
    """Read controller transforms across a frame range in one update-graph walk.

    ``step`` samples every Nth frame; endpoints are inclusive. Much cheaper than
    calling ``read_telemetry`` once per frame.
    """
    return _call(
        "telemetry_read_range",
        controller_ids=controller_ids,
        frame_start=frame_start,
        frame_end=frame_end,
        step=step,
        local=local,
    )


@mcp.tool()
def get_object_transform(object_name: str, frame: int = 0, local: bool = True) -> dict:
    """Read Position + Rotation + Scale for one object at ``frame``."""
    return _call("object_transform_get", object_name=object_name, frame=frame, local=local)


@mcp.tool()
def list_object_attributes(object_name: str) -> dict:
    """List every attribute node on an object's root group.

    Discovery aid: tells you which attributes (Position, Rotation, Local Scale,
    IK weights, ...) exist before you address one in ``execute_csc_code``.
    """
    return _call("object_attributes_list", object_name=object_name)


# ----------------------------------------------------------------------------
# AutoPosing / AutoPhysics
# ----------------------------------------------------------------------------


@mcp.tool()
def run_autoposing() -> dict:
    """Run the AutoPosing action on the current frame.

    Warning (checked live on 2026.2.3): this does not re-pose the body after
    ``set_controller_position``. AutoPosing's controllers are tool objects the script API
    cannot move, so a moved hand only bends its elbow and the rest stays put. Read
    ``cascadeur_guide("autoposing")`` for the routes that do move the whole body.
    """
    return _call("autopose_run")


@mcp.tool()
def run_autophysics(timeout_sec: float = 30.0) -> dict:
    """Request native Snap to Auto Physics; completion is not verified.

    Returns status="requested", completion_verified=false and converged=null.
    The action exposes no solver completion signal. Inspect native feedback and
    resulting motion separately. timeout_sec remains accepted for compatibility
    but is ignored: sleeping on Cascadeur's main thread can delay native work,
    and unchanged key counts cannot establish physical convergence.
    """
    return _call("autophysics_run", timeout_sec=timeout_sec)


# ----------------------------------------------------------------------------
# FBX I/O
# ----------------------------------------------------------------------------


@mcp.tool()
def import_fbx(path: str, target: str = "scene") -> dict:
    """Import an FBX file.

    ``target="scene"`` loads the whole file as scene contents;
    ``target="animation"`` imports animation only into the current scene.
    """
    return _call("fbx_import", path=path, target=target)


@mcp.tool()
def export_fbx(path: str, skip_pass_reason: str | None = None) -> dict:
    """Export the current scene to a binary FBX (baked animation, Y-up).

    Refused until the full pass has run after the last animation edit: setup_contacts,
    physics_pass (AutoPhysics on and snapped, collision cleaning) and a passing
    take_audit. ``pass_status`` shows what is missing. If a step truly does not apply
    (a static prop, a pose library), give ``skip_pass_reason``; the reply repeats it and
    you must tell the user what was skipped.

    Large scenes can exceed the script server's ~30s call cap. If the call times
    out the export may still be in progress: check the file before retrying.
    """
    gate = pass_ledger.gate(
        current_scene_name() if pass_ledger.enabled() else None, skip_pass_reason
    )
    result = _call("fbx_export", path=path)
    if isinstance(result, dict):
        result.update(gate)
    return result


@mcp.tool()
def pass_status() -> dict:
    """Which steps of the full Cascadeur pass are missing (pinned scene, else the visible tab).

    Every take, and every edit of an existing or library clip, needs contacts
    (setup_contacts), AutoPhysics with collision cleaning (physics_pass) and a passing
    take_audit, each run after the last edit. The export tools refuse until then.
    """
    return pass_ledger.status(current_scene_name(pinned_scene()))


# ----------------------------------------------------------------------------
# Scene file I/O
# ----------------------------------------------------------------------------


def _scene_identity() -> tuple[str | None, str | None]:
    """The visible scene's ledger key and tab name. Never raises: a save must not fail on it."""
    try:
        info = _connection().request("scene_info", {})
        tab = info.get("scene_name") if isinstance(info, dict) else None
        return current_scene_name(), tab
    except Exception:  # pragma: no cover - needs a live Cascadeur
        return None, None


def _follow_save_as(before_key: str | None, before_tab: str | None, path: str) -> dict | None:
    """After a save under a new name, move the pin and the pass record to the new tab.

    Found live 2026-12-02: a model saved its working scene as ``blocking-v01.casc`` halfway
    through. The pin still named the old tab ("matched 0 open scenes") and the physics
    pass was recorded under the new file while the contacts sat under the old one, so the
    take read as never having had a full pass.
    """
    from pathlib import Path

    new_key = str(path).replace("\\", "/")
    new_tab = Path(path).name
    if not before_key or before_key == new_key:
        return None
    moved: dict[str, Any] = {"from": before_tab or before_key, "to": new_tab}
    try:
        moved["pass_record_moved"] = pass_ledger.rename(before_key, new_key)
        pin = pipeline_tools._target_scene
        if before_tab and pin == before_tab:
            pipeline_tools._target_scene = new_tab
            moved["pin_moved"] = True
        elif pin and pin.replace("\\", "/").lower() == before_key.lower():
            pipeline_tools._target_scene = new_key  # pinned by path: follow the file
            moved["pin_moved"] = True
    except Exception as exc:  # pragma: no cover - bookkeeping must never fail a save
        print(f"marionette save-as bookkeeping failed: {exc}", file=sys.stderr)
    return moved


@mcp.tool()
def save_scene(
    path: str | None = None,
    project: str | None = None,
    take: str | None = None,
    new_version: bool = False,
) -> dict:
    """Save the current scene, filed under a name that says what it is.

    Give ``project`` (the job: character and move, e.g. ``"cascy-walk-cycle"``) and
    ``take`` (what this file is: ``"blocking"``, ``"after-physics"``). The scene goes to
    ``Documents/Cascadeur/marionette-projects/<project>/<take>-v01.casc``. Saving the same take
    again replaces its latest version; ``new_version=True`` starts ``-v02``, ``-v03``...
    Start a new version before a risky step (physics, a re-block), so the old one is the
    way back. Names that say nothing (``scene``, ``test``, ``untitled``) are refused.
    The reply's ``put_files_here`` gives the matching folders for this take's renders,
    exports and reference digests; use them instead of loose temp folders.

    ``path`` saves to an exact file instead (for a location the user named). With nothing
    given, a scene that already has a file is saved in place.

    Saving under a new name renames the tab. The ``use_scene`` pin and the scene's pass
    record (contacts, physics, audit) move to the new name with it; ``renamed_tab`` in the
    reply says so. When a task tells you to work in one given file, call ``save_scene()``
    with no arguments so that file keeps its name.

    Cascadeur writes large scenes asynchronously, so this tool waits briefly for
    the file to hit disk before returning ``exists``/``size_bytes``.
    """
    import time
    from pathlib import Path

    from marionette_mcp import naming

    note = None
    in_place = not (path or project or take)
    if project or take:
        if path:
            raise ValueError("give either path, or project and take, not both")
        if not (project and take):
            raise ValueError("project and take go together: the job, and what this file is")
        path = str(naming.take_path(project, take, new_version))
    elif path:
        note = naming.name_note(path)
    else:
        current = current_scene_name()
        if not current or not current.lower().endswith(".casc"):
            raise ValueError(
                "this scene has no file yet: call save_scene(project=..., take=...) to file it"
            )
        path = current

    before_key, before_tab = (None, None) if in_place else _scene_identity()
    result = _call("save_scene", path=path)
    if isinstance(result, dict) and not in_place:
        moved = _follow_save_as(before_key, before_tab, path)
        if moved:
            result["renamed_tab"] = moved
    if note and isinstance(result, dict):
        result["name_note"] = note
    if project and isinstance(result, dict):
        # Where this take's other files belong, so renders and exports sit next to it.
        saved = Path(path)
        result["put_files_here"] = {
            "renders": str(saved.parent / "renders" / saved.stem),
            "exports": str(saved.parent / "exports" / (saved.stem + ".fbx")),
            "reference": str(saved.parent / "reference"),
        }
    target = result.get("path") if isinstance(result, dict) else None
    if target and not result.get("exists"):
        deadline = time.monotonic() + 10.0
        candidate = Path(target)
        while time.monotonic() < deadline:
            if candidate.exists():
                result["exists"] = True
                result["size_bytes"] = candidate.stat().st_size
                result["save_pending"] = False
                break
            time.sleep(0.1)
    return result


@mcp.tool()
def load_scene(path: str) -> dict:
    """Open a ``.casc`` file in a new tab, or switch to its tab when it is already open.

    Loading a file that is already open makes a second "<name> (1)" tab whose autosave
    fails ("already opened in another tab"), so an open file is switched to instead.
    Call ``close_spare_tabs`` when a step is finished so tabs do not pile up.
    """
    switched = _connection().request("exec_csc", {"code": _SWITCH_TAB_CODE.format(path=path)})
    if isinstance(switched, dict) and "'switched': True" in str(switched.get("repr")):
        return {
            "path": path,
            "loaded": True,
            "method": "switched to the open tab",
            "note": "This file was already open, so nothing was read from disk: the tab "
            "holds the scene as it was last left, edits, locks and all. For a clean "
            "start, load a copy under a new file name",
        }
    return _call("load_scene", path=path)


_SWITCH_TAB_CODE = """
import csc, os
_sm = csc.app.get_application().get_scene_manager()
_want = os.path.normcase(os.path.abspath({path!r}))
_hit = None
for _s in _sm.scenes():
    _p = _s.get_path_name() or ''
    if _p and os.path.normcase(os.path.abspath(_p)) == _want:
        _hit = _s
        break
if _hit is not None:
    _sm.set_current_scene(_hit)
result = {{'switched': _hit is not None}}
"""


@mcp.tool()
def close_spare_tabs() -> dict:
    """Save every open scene, then list the spare tabs (and close them when that is on).

    Run it at the end of a step. Each ``load_scene`` opens a new tab and every tab
    holds memory; nine forgotten tabs held about 14 GB. Nothing is lost: all scenes
    are saved to their own files first.

    Closing a tab from a script crashed Cascadeur 2026.2.3, so by default this only
    saves and reports ``spare`` tabs for the user to close by hand. With
    ``MARIONETTE_CLOSE_TABS=1`` it closes them, one per call, and never the visible tab.
    """
    saved = _autosave()
    state = open_tabs()
    spare = [tab for tab, _path in state["tabs"] if tab != state["visible"]]
    if not tab_closing_enabled():
        return {
            "saved": saved,
            "closed": [],
            "kept": state["visible"],
            "spare": spare,
            "note": CLOSING_OFF,
        }
    closed = [tab for tab in spare if close_tab(name=tab).get("closed")]
    return {
        "saved": saved,
        "closed": closed,
        "kept": state["visible"],
        "spare": [tab for tab in spare if tab not in closed],
    }


@mcp.tool()
def new_scene() -> dict:
    """Create a fresh empty scene."""
    return _call("new_scene")


# ----------------------------------------------------------------------------
# Hierarchy
# ----------------------------------------------------------------------------


@mcp.tool()
def get_object_hierarchy() -> dict:
    """Return the object hierarchy as ``{id, name, parent_id, child_ids}`` rows.

    Use it to understand the rig structure — which controllers attach to which
    joints — without introspecting ``csc.*`` by hand.
    """
    return _call("object_hierarchy")


# ----------------------------------------------------------------------------
# Layer state
# ----------------------------------------------------------------------------


@mcp.tool()
def set_layer_visible(layer_id: str, visible: bool) -> dict:
    """Show/hide an animation layer."""
    return _call("layer_visible_set", layer_id=layer_id, visible=visible)


@mcp.tool()
def set_layer_locked(layer_id: str, locked: bool) -> dict:
    """Lock/unlock an animation layer against edits."""
    return _call("layer_locked_set", layer_id=layer_id, locked=locked)


@mcp.tool()
def add_layer(name: str, parent_id: str | None = None) -> dict:
    """Create a new animation layer under the scene root (or ``parent_id``)."""
    return _call("layer_add", name=name, parent_id=parent_id)


@mcp.tool()
def delete_layer(layer_id: str) -> dict:
    """Delete an animation layer by id."""
    return _call("layer_delete", layer_id=layer_id)


@mcp.tool()
def get_active_layer() -> dict:
    """Return the timeline layer selection (layer-editor semantics).

    Cascadeur 2026.2 has no separate "active editing layer" object; marionette-mcp maps
    this tool to the timeline layers selection: the included layer ids plus the
    top layer. Responses carry ``"semantics": "timeline-layer-selection"`` with
    layer ids, names and key counts.
    """
    return _call("active_layer_get")


@mcp.tool()
def set_active_layer(layer_id: str) -> dict:
    """Select a single timeline layer (see ``get_active_layer``).

    Replaces the timeline layer selection with ``layer_id``; timeline keyframes
    then land on that layer. Same ``"semantics": "timeline-layer-selection"``
    contract.
    """
    return _call("active_layer_set", layer_id=layer_id)


# ----------------------------------------------------------------------------
# Object edit
# ----------------------------------------------------------------------------


@mcp.tool()
def delete_object(object_name: str) -> dict:
    """Delete an object (and its subtree) by name."""
    return _call("object_delete", object_name=object_name)


@mcp.tool()
def duplicate_object(object_name: str) -> dict:
    """Duplicate an object and return the newly created object names.

    Two dispatches: 2026.2.3's bundled duplicate command needs the selection made in a
    previous scene update, so the tool selects first and then runs the command.
    """
    _call("object_duplicate", object_name=object_name)
    return _call("object_duplicate_finish", object_name=object_name)


# ----------------------------------------------------------------------------
# Selection helpers
# ----------------------------------------------------------------------------


@mcp.tool()
def selection_filter(pattern: str, mode: str = "contains") -> dict:
    """Replace the selection with objects whose name matches ``pattern``.

    ``mode`` is one of ``contains`` (default), ``prefix``, ``suffix``, ``regex``.
    Handy for batch work, e.g. ``selection_filter("_Box", "suffix")`` selects
    every box controller.
    """
    return _call("selection_filter", pattern=pattern, mode=mode)


@mcp.tool()
def selection_extend(object_names: list[str]) -> dict:
    """Add names to the current selection (set union); reports ``missing`` names."""
    return _call("selection_extend", object_names=object_names)


@mcp.tool()
def selection_subtract(object_names: list[str]) -> dict:
    """Remove names from the current selection (set difference)."""
    return _call("selection_subtract", object_names=object_names)


# ----------------------------------------------------------------------------
# Undo / viewport
# ----------------------------------------------------------------------------


@mcp.tool()
def undo() -> dict:
    """Invoke Cascadeur's undo (``Scene.Undo``)."""
    return _call("undo")


@mcp.tool()
def redo() -> dict:
    """Invoke Cascadeur's redo (``Scene.Redo``)."""
    return _call("redo")


@mcp.tool()
def screenshot_viewport(path: str | None = None, wait_sec: float = 10.0) -> dict:
    """Capture the 3D viewport to a PNG and return the written path/size.

    If ``path`` is omitted a timestamped file is generated. Cascadeur renders
    asynchronously, so this tool submits the render and waits up to ``wait_sec``
    for the file to appear before returning ``exists``/``size_bytes``.
    """
    result = _call("viewport_screenshot", path=path)
    target = result.get("path") if isinstance(result, dict) else None
    if target and not result.get("exists"):
        import time
        from pathlib import Path

        deadline = time.monotonic() + max(0.0, wait_sec)
        candidate = Path(target)
        while time.monotonic() < deadline:
            if candidate.exists():
                result["exists"] = True
                result["size_bytes"] = candidate.stat().st_size
                break
            time.sleep(0.1)
    return result


# ----------------------------------------------------------------------------
# Resources
# ----------------------------------------------------------------------------


@mcp.resource("csc://schema")
def csc_schema() -> str:
    """Live ``csc.*`` API surface from the running Cascadeur, as JSON.

    Dumped by marionette-mcp's in-app runtime at read time, so it matches the exact
    Cascadeur version you are driving — use it as ground truth for any
    ``execute_csc_code`` / ``run_script`` work.
    """
    result = _call("schema_get")
    return result.get("schema_json", "{}")


# ----------------------------------------------------------------------------
# Entry point
# ----------------------------------------------------------------------------


# Pipeline tools, the knowledge layer and the toolset switches register themselves on
# ``mcp`` at import time.
from marionette_mcp import knowledge, pipeline_tools, toolsets  # noqa: E402,F401


def _advertise_tool_list_changes() -> None:
    """Declare ``tools.listChanged`` so clients refresh after ``enable_toolset``."""
    from mcp.server.lowlevel.server import NotificationOptions

    lowlevel = mcp._mcp_server
    original = lowlevel.create_initialization_options

    def create_initialization_options(notification_options=None, experimental_capabilities=None):
        return original(
            notification_options or NotificationOptions(tools_changed=True),
            experimental_capabilities,
        )

    lowlevel.create_initialization_options = create_initialization_options


def main() -> None:
    toolsets.configure_from_env()
    _advertise_tool_list_changes()
    mcp.run()


if __name__ == "__main__":
    # ``python -m marionette_mcp.server`` runs this file as ``__main__``, a separate module
    # object from ``marionette_mcp.server``. The pipeline tools register on the imported
    # module's ``mcp``, so serve that one or they would be missing from the server.
    from marionette_mcp import server as _server

    _server.main()
