"""Toolsets: the tools grouped by job, served as one list that never changes mid-session.

The server lists every tool from the start. Clients with tool search (Claude Code) load
the names up front and fetch a tool's definition only when the model needs it, so hiding
tools saves nothing there and costs a round trip. MCP 2026-07-28 also expects
``tools/list`` to be the same for every connection, which rules out turning sets on per
session. ``list_toolsets`` stays as a map of the groups.

``MARIONETTE_TOOLSETS`` (the older ``CASCADEUR_MCP_TOOLSETS`` and ``POPPET_TOOLSETS`` still
work) narrows the list for a client without tool search: a comma-separated list of set
names, fixed when the server starts. ``core`` is always included. Default: ``all``.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from typing import Any

from marionette_mcp.server import mcp

ENV = "MARIONETTE_TOOLSETS"
ENV_ALIAS = "POPPET_TOOLSETS"
DEFAULT = "all"


@dataclass(frozen=True)
class Toolset:
    description: str
    tools: tuple[str, ...]


TOOLSETS: dict[str, Toolset] = {
    "core": Toolset(
        "The animation loop: link check, scene files, reference digests, AutoPosing, contacts, "
        "physics pass, lint, render, audit, export, the guide and API search.",
        (
            "cascadeur_preflight",
            "get_scene_info",
            "use_scene",
            "save_scene",
            "load_scene",
            "undo",
            "list_objects",
            "set_current_frame",
            "keys_report",
            "set_controller_position",
            "set_controller_rotation",
            "drag_controller",
            "set_interpolation",
            "select_interval",
            "setup_contacts",
            "lint_take",
            "measure_motion",
            "physics_pass",
            "render_frames",
            "digest_video",
            "digest_take",
            "compare_digests",
            "take_audit",
            "pass_status",
            "export_fbx",
            "list_dialogs",
            "answer_dialog",
            "list_actions",
            "run_action",
            "execute_csc_code",
            "cascadeur_guide",
            "search_cascadeur_api",
            "get_cascadeur_api",
            "list_toolsets",
        ),
    ),
    "blocking": Toolset(
        "Exact pose placement and reads: whole-body pose specs, AutoPosing locks, rest poses, "
        "rig audit, fingers, telemetry and motion sampling.",
        (
            "block_poses",
            "block_walk_cycle",
            "set_pose_keys",
            "autoposing_locks",
            "lock_controllers",
            "get_rig_rest",
            "rig_audit",
            "pose_fingers",
            "capture_finger_rest",
            "set_controller_scale",
            "read_telemetry",
            "read_telemetry_range",
            "sample_motion",
            "get_object_transform",
        ),
    ),
    "physics": Toolset(
        "Fine control of contacts and AutoPhysics: per-point physics/IK properties, fulcrum "
        "spans, per-frame AutoPhysics weights, physics settings panels, box obstacles.",
        (
            "get_point_physics",
            "set_point_physics",
            "set_fulcrum_spans",
            "set_autophysics_frames",
            "get_physics_settings",
            "set_physics_setting",
            "add_box_obstacle",
            "run_autophysics",
        ),
    ),
    "takes": Toolset(
        "Whole-take edits: retime, mirror, copy between rigs, unbake, time warps.",
        ("retime_take", "mirror_take", "copy_take", "unbake_take", "retime_keys"),
    ),
    "layers": Toolset(
        "Animation layers and raw keyframes.",
        (
            "list_layers",
            "get_keyframes",
            "add_keyframe",
            "remove_keyframe",
            "bake_range",
            "add_layer",
            "delete_layer",
            "set_layer_visible",
            "set_layer_locked",
            "get_active_layer",
            "set_active_layer",
        ),
    ),
    "selection": Toolset(
        "Read and change the selection.",
        (
            "get_selection",
            "set_selection",
            "clear_selection",
            "selection_filter",
            "selection_extend",
            "selection_subtract",
        ),
    ),
    "scene": Toolset(
        "Scene management and object inspection: new scene, tabs, FBX import, hierarchy, "
        "attributes, delete and duplicate.",
        (
            "new_scene",
            "close_spare_tabs",
            "import_fbx",
            "get_object_hierarchy",
            "list_object_attributes",
            "delete_object",
            "duplicate_object",
            "get_current_frame",
            "redo",
        ),
    ),
    "review": Toolset(
        "Viewport camera and stills: viewport mode and camera, screenshots, contact sheets.",
        ("set_viewport", "make_contact_sheet", "screenshot_viewport"),
    ),
    "unreal": Toolset(
        "Unreal round trip: upright UE clip import, joints-only export, game-camera review sheet.",
        ("import_ue_clip", "export_ue_clip", "review_sheet"),
    ),
    "raw": Toolset(
        "Low-level escape hatches: raw script server calls, link status, actions by ID.",
        ("run_script", "get_script_server_status", "call_action", "run_autoposing"),
    ),
}

_served: set[str] = set(TOOLSETS)


def owner_of(tool_name: str) -> str | None:
    for name, ts in TOOLSETS.items():
        if tool_name in ts.tools:
            return name
    return None


def requested_toolsets(value: str | None = None) -> tuple[set[str], list[str]]:
    """Parse the env value into (known set names, unknown names). ``all`` means every set."""
    raw = (
        value
        if value is not None
        else (os.environ.get(ENV) or os.environ.get(ENV_ALIAS) or DEFAULT)
    )
    names = {n.strip().lower() for n in raw.split(",") if n.strip()}
    if "all" in names:
        return set(TOOLSETS), []
    unknown = sorted(n for n in names if n not in TOOLSETS)
    return ({n for n in names if n in TOOLSETS} | {"core"}), unknown


def _tool_registry() -> dict[str, Any]:
    return mcp._tool_manager._tools  # FastMCP 1.x keeps registered tools here


def apply_toolsets(names: set[str]) -> list[str]:
    """Serve only the sets in ``names``; return the tool names left out.

    Call it once, before the server starts: the list must not change during a session.
    """
    _served.clear()
    _served.update(names)
    keep = {t for n in names for t in TOOLSETS[n].tools}
    registry = _tool_registry()
    dropped = []
    for tool_name in list(registry):
        # A tool no set claims stays served, so a new tool is never lost by accident.
        if tool_name not in keep and owner_of(tool_name) is not None:
            registry.pop(tool_name)
            dropped.append(tool_name)
    return dropped


def configure_from_env() -> None:
    names, unknown = requested_toolsets()
    if unknown:
        print(
            f"[marionette-mcp] unknown toolsets ignored: {', '.join(unknown)}; "
            f"known: {', '.join(TOOLSETS)}, all",
            file=sys.stderr,
        )
    if names != set(TOOLSETS):
        apply_toolsets(names)


@mcp.tool(
    annotations={
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    }
)
def list_toolsets() -> dict:
    """Map of marionette-mcp's tools grouped by job, and which groups this server serves.

    Every group is served unless the server was started with ``MARIONETTE_TOOLSETS`` set to
    a narrower list. For example: ``physics`` for per-point fulcrum and AutoPhysics
    settings, ``takes`` to retime or mirror a whole take, ``blocking`` for exact whole-body
    placement, ``unreal`` for the Unreal round trip.
    """
    result: dict[str, Any] = {
        "toolsets": [
            {
                "name": name,
                "served": name in _served,
                "description": ts.description,
                "tools": list(ts.tools),
            }
            for name, ts in TOOLSETS.items()
        ]
    }
    missing = [name for name in TOOLSETS if name not in _served]
    if missing:
        result["note"] = (
            f"Not served by this server: {', '.join(missing)}. Restart it with "
            f"{ENV}=all (or add the set names) to use those tools."
        )
    return result
