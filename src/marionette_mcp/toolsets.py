"""Toolsets: show the model a small core set of tools and let it turn on the rest.

86 tools at once is too many: the model skims, picks the wrong one and misses the
workflow. Like the GitHub MCP server's dynamic toolsets, marionette-mcp starts with the
``core`` set plus two discovery tools, ``list_toolsets`` and ``enable_toolset``. Turning a
set on adds its tools to the live server and notifies the client that the tool list changed.

``MARIONETTE_TOOLSETS`` (the older ``CASCADEUR_MCP_TOOLSETS`` and ``POPPET_TOOLSETS`` still
work) chooses what is on at start: a comma-separated list of set names, or ``all`` for every
tool. Default: ``core``.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from typing import Any

from mcp.server.fastmcp import Context

from marionette_mcp.server import mcp

ENV = "MARIONETTE_TOOLSETS"
ENV_ALIAS = "POPPET_TOOLSETS"
DEFAULT = "core"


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
            "enable_toolset",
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

_hidden: dict[str, Any] = {}
_enabled: set[str] = set()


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
    """Hide every tool outside ``names``; return the hidden tool names."""
    _enabled.clear()
    _enabled.update(names)
    keep = {t for n in names for t in TOOLSETS[n].tools}
    registry = _tool_registry()
    hidden = []
    for tool_name in list(registry):
        # A tool no set claims stays visible, so a new tool is never lost by accident.
        if tool_name not in keep and owner_of(tool_name) is not None:
            _hidden[tool_name] = registry.pop(tool_name)
            hidden.append(tool_name)
    return hidden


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
    else:
        _enabled.update(TOOLSETS)


@mcp.tool()
def list_toolsets() -> dict:
    """The tool sets of marionette-mcp, which are on, and the tools in each.

    Only ``core`` is on at first. Turn another set on with ``enable_toolset(name)`` when a
    task needs it (for example ``physics`` for per-point fulcrum and AutoPhysics settings,
    ``takes`` to retime or mirror a whole take, ``blocking`` for exact whole-body placement).
    """
    enabled = _enabled or set(TOOLSETS)
    return {
        "toolsets": [
            {
                "name": name,
                "enabled": name in enabled,
                "description": ts.description,
                "tools": list(ts.tools),
            }
            for name, ts in TOOLSETS.items()
        ]
    }


@mcp.tool()
async def enable_toolset(name: str, ctx: Context) -> dict:
    """Turn on a tool set (see ``list_toolsets``) so its tools appear. ``all`` turns on every set.

    The client is told the tool list changed. If its tools don't appear, the client ignores
    that notice: restart the server with ``MARIONETTE_TOOLSETS=all``.
    """
    wanted = list(TOOLSETS) if name.strip().lower() == "all" else [name.strip().lower()]
    unknown = [n for n in wanted if n not in TOOLSETS]
    if unknown:
        return {"error": f"Unknown toolset {name!r}.", "toolsets": list(TOOLSETS)}
    registry = _tool_registry()
    added = []
    for set_name in wanted:
        for tool_name in TOOLSETS[set_name].tools:
            tool = _hidden.pop(tool_name, None)
            if tool is not None:
                registry[tool_name] = tool
                added.append(tool_name)
        _enabled.add(set_name)
    notified = False
    if added:
        try:
            await ctx.session.send_tool_list_changed()
            notified = True
        except Exception:  # pragma: no cover - depends on the client session
            notified = False
    return {"enabled": wanted, "added_tools": added, "client_notified": notified}
