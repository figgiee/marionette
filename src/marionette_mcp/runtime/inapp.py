"""marionette-mcp in-app runtime — executed *inside* Cascadeur 2026.2+.

This file is not imported by the MCP server process. Its source text is shipped
to Cascadeur's built-in MCP script server (``Scripts -> MCP -> Start script
server``) on the first tool call, then executed there as a private module named
``marionette_rt``. The Cascadeur side of marionette-mcp therefore has **no install step**.

Contract with the MCP side (see ``src/marionette_mcp/_expression.py``)::

    dispatch(request_json, scene, csc, app) -> str

``request_json`` is ``{"command": str, "params": {...}}`` and the return value is
a JSON string ``{"status": "success", "result": ...}`` or
``{"status": "error", "message": str, "traceback": str}``.

Every handler runs on Cascadeur's Qt main thread, inside a ``scene_idle`` event —
the same context bundled Cascadeur commands run in — so mutating handlers use the
same undo-friendly ``scene.modify*`` patterns as Nekki's own scripts.

The handlers below were migrated from marionette-mcp 0.6's file-queue dispatchers; the
command names and parameter shapes are unchanged so the MCP tool surface (and
any agent prompt written against it) keeps working.
"""

from __future__ import annotations

import json
import os
import sys
import time
import traceback

# Bump when the wire contract or handler semantics change. The MCP client reads
# this value out of the source text (see runtime/__init__.py) and re-bootstraps
# the in-app module whenever the running version differs.
RUNTIME_VERSION = "1.2.0"

# Calls known to take Cascadeur down when made from script (2026.2.3). Refused by
# every code-running handler; render frames with render_frames instead.
BLOCKED_CALLS = ("play_to_video_file",)


def _refuse_blocked(code):
    for name in BLOCKED_CALLS:
        if name in code:
            raise ValueError(
                f"{name} crashed Cascadeur 2026.2.3 when called from script; "
                "use the render_frames tool (still per frame, encoded outside Cascadeur)"
            )


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def dispatch(request_json, scene, csc, app):
    """JSON entry point used by the expression the MCP server submits."""
    try:
        request = json.loads(request_json)
        message = {
            "type": request.get("command"),
            "params": request.get("params") or {},
        }
        response = _dispatch_legacy(message, scene)
    except Exception:
        response = {
            "status": "error",
            "message": "malformed marionette-mcp request",
            "traceback": traceback.format_exc(),
        }
    try:
        return json.dumps(response, default=_json_default)
    except Exception:
        return json.dumps(
            {
                "status": "error",
                "message": "in-app result was not JSON-serialisable",
                "traceback": traceback.format_exc(),
            }
        )


def _json_default(obj):
    """Last-resort encoder for Cascadeur API values (ObjectId and friends)."""
    try:
        return str(obj)
    except Exception:
        return repr(obj)


# ---------------------------------------------------------------------------
# Helpers (csc utilities adapted from Cascadeur's common/selection_operations.py)
# ---------------------------------------------------------------------------


def _dispatch_legacy(message, scene):
    """Route a single request to its handler and wrap the response."""
    cmd_type = message.get("type")
    params = message.get("params") or {}
    handler = _HANDLERS.get(cmd_type)
    if handler is None:
        return {"status": "error", "message": f"unknown command: {cmd_type!r}"}
    try:
        if params.get("scene_name"):
            scene = _scene_by_name(params["scene_name"])
        result = handler(params, scene)
        return {"status": "success", "result": result}
    except Exception as e:
        return {
            "status": "error",
            "message": f"{type(e).__name__}: {e}",
            "traceback": traceback.format_exc(),
        }


def _norm_path(path):
    return str(path or "").replace("\\", "/").lower()


def _view_scene_by_name(name):
    """View scene of the open tab ``name``: a tab name (exact, else unique prefix) or the
    scene file's full path. No tab switch.

    Two open files of the same name in different folders can only be told apart by path.
    """
    import csc

    views = list(csc.app.get_application().get_scene_manager().scenes())
    names = [v.name() for v in views]
    matches = []
    if "/" in name or "\\" in name:
        matches = [v for v in views if _norm_path(v.get_path_name()) == _norm_path(name)]
    matches = (
        matches
        or [v for v in views if v.name() == name]
        or [v for v in views if v.name().startswith(name)]
    )
    if len(matches) > 1:
        paths = [v.get_path_name() or v.name() for v in matches]
        raise ValueError(
            f"scene {name!r} matched {len(matches)} open scenes. Pass the file's full path to "
            f"pick one: {paths}"
        )
    if not matches:
        raise ValueError(f"scene {name!r} matched 0 open scenes; open: {names}")
    return matches[0]


def _scene_by_name(name):
    """Domain scene of the open tab named ``name`` (exact, else unique prefix); no tab switch."""
    return _view_scene_by_name(name).domain_scene()


def _safe_repr(obj):
    try:
        r = repr(obj)
        return r if len(r) <= 500 else r[:500] + "..."
    except Exception:
        return "<unrepresentable>"


def _id_str(obj_id):
    """Compact string form of a csc.model.ObjectId for transport."""
    try:
        return str(obj_id)
    except Exception:
        return repr(obj_id)


def _selected_obj_ids(scene):
    """Return list of selected csc.model.ObjectId values (filter out non-objects)."""
    import csc

    sel = scene.selector().selected()
    return [sid for sid in sel.ids if isinstance(sid, csc.model.ObjectId)]


def _all_object_ids(scene):
    return list(scene.model_viewer().get_objects())


def _object_name(scene, obj_id):
    try:
        return scene.model_viewer().get_object_name(obj_id)
    except Exception:
        return None


def _find_obj_by_name(scene, name):
    """Return first ObjectId whose name matches, or None."""
    mv = scene.model_viewer()
    for oid in mv.get_objects():
        try:
            if mv.get_object_name(oid) == name:
                return oid
        except Exception:
            continue
    return None


def _checked_modify(scene, title, callback, *, session=False, update=False):
    """Run a ``scene.modify*`` call and treat an explicit ``False`` as failure.

    Cascadeur logs modify-callback exceptions to its event log and returns
    ``False`` instead of re-raising them (documented by the 2026.2 shipped script
    server). Ignoring that return value is how a handler reports success while
    nothing changed, so every mutating handler routes through here.

    ``session`` selects the ``*_with_session`` variants; ``update`` selects the
    ``*_update*`` variants (both may be set).
    """
    import functools

    caught = {}

    @functools.wraps(callback)  # keeps the callback's signature visible to introspection
    def guarded(*args):
        # Cascadeur swallows the callback's exception, so keep it to report it ourselves.
        try:
            return callback(*args)
        except Exception as exc:
            import traceback

            tb = traceback.extract_tb(exc.__traceback__)
            caught["error"] = f"{type(exc).__name__}: {exc}"
            caught["line"] = tb[-1].lineno if tb else None
            raise

    if session and update:
        ok = scene.modify_update_with_session(title, guarded)
    elif session:
        ok = scene.modify_with_session(title, guarded)
    elif update:
        ok = scene.modify_update(title, guarded)
    else:
        ok = scene.modify(title, guarded)
    if ok is False:
        if caught:
            raise RuntimeError(
                f"Cascadeur rejected {title!r}: {caught['error']} (runtime line {caught['line']})"
            )
        raise RuntimeError(
            f"Cascadeur rejected {title!r}: the modify callback failed "
            "(traceback is in Cascadeur's event log)"
        )
    return ok


def _animation_range(scene):
    """Return ``(first, last)`` frames covering the scene animation.

    Verified stub: ``csc.domain.Scene.data_viewer()`` ->
    ``csc.model.DataViewer.get_animation_size()`` (a frame count).
    """
    try:
        size = int(scene.data_viewer().get_animation_size())
        return 0, max(0, size - 1)
    except Exception:
        frame = int(scene.get_current_frame() or 0)
        return frame, frame


# ============================================================================
# Core
# ============================================================================


def _d_echo(params, scene):
    return params


def _d_exec_csc(params, scene):
    """Run arbitrary Python in Cascadeur's interpreter. Escape hatch."""
    code = params.get("code", "")
    if not isinstance(code, str):
        raise ValueError("'code' must be a string")
    _refuse_blocked(code)
    import csc

    import contextlib
    import io

    ns = {"csc": csc, "scene": scene, "_result": None}
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
        try:
            ns["_result"] = eval(code, ns)
        except SyntaxError:
            exec(code, ns)
    if ns.get("_result") is None and "result" in ns:
        ns["_result"] = ns["result"]
    out = buffer.getvalue()
    return {
        "repr": _safe_repr(ns.get("_result")),
        "stdout": out[-20000:],
        "stdout_truncated": len(out) > 20000,
    }


def _d_call_action(params, scene):
    """Invoke a Cascadeur action by ID. Fire-and-forget."""
    import csc

    action_id = params.get("action_id")
    if not isinstance(action_id, str):
        raise ValueError("'action_id' must be a string")
    app = csc.app.get_application()
    am = app.get_action_manager()
    am.call_action(action_id)
    return {"action_id": action_id, "invoked": True}


def _d_scene_info(params, scene):
    """Return scene metadata using the real csc.domain.Scene API surface."""
    import csc

    info = {"has_scene": True}
    try:
        info["current_frame"] = scene.get_current_frame()
    except Exception as e:
        info["current_frame_error"] = str(e)

    try:
        info["object_count"] = len(scene.model_viewer().get_objects())
    except Exception as e:
        info["object_count_error"] = str(e)

    try:
        info["layer_count"] = len(list(scene.layers_viewer().all_layer_ids()))
    except Exception as e:
        info["layer_count_error"] = str(e)

    try:
        info["selection_count"] = len(_selected_obj_ids(scene))
    except Exception as e:
        info["selection_count_error"] = str(e)

    # View-scene name + animation_boundary live on csc.view.Scene, not domain scene.
    try:
        view_scene = csc.app.get_application().current_scene()
        # the resolved full tab name, so a pin by prefix is stored unambiguously
        target = (
            _view_scene_by_name(params["scene_name"]) if params.get("scene_name") else view_scene
        )
        info["scene_name"] = target.name()
        # The file this reply is about. With a scene pinned it is the pinned one, which is
        # not always the tab on screen: ``current_tab`` and ``current_tab_path`` are that.
        info["scene_path"] = target.get_path_name()
        info["current_tab"] = view_scene.name()
        info["current_tab_path"] = view_scene.get_path_name()
    except Exception as e:
        info["scene_name_error"] = str(e)

    return info


# ============================================================================
# Selection
# ============================================================================


def _d_selection_get(params, scene):
    """List selected objects with name + id."""
    out = []
    for oid in _selected_obj_ids(scene):
        out.append({"id": _id_str(oid), "name": _object_name(scene, oid)})
    return {"selected": out, "count": len(out)}


def _d_selection_set(params, scene):
    """Replace selection by object name list. Uses modify_with_session for undo."""
    import csc

    names = params.get("object_names", [])
    if not isinstance(names, list):
        raise ValueError("'object_names' must be a list")

    resolved = []
    missing = []
    for n in names:
        oid = _find_obj_by_name(scene, n)
        if oid is None:
            missing.append(n)
        else:
            resolved.append(oid)

    focus = resolved[0] if resolved else csc.model.ObjectId.null()

    def mod(model, update, sc, session):
        session.take_selector().select(set(resolved), focus)

    # csc.domain.Scene.modify_with_session(str, Callable) -> bool
    _checked_modify(scene, "marionette-mcp: set selection", mod, session=True)
    return {
        "requested": names,
        "resolved_count": len(resolved),
        "missing": missing,
    }


def _d_selection_clear(params, scene):
    """Clear the selection."""
    import csc

    def mod(model, update, sc, session):
        session.take_selector().select(set(), csc.model.ObjectId.null())

    _checked_modify(scene, "marionette-mcp: clear selection", mod, session=True)
    return {"cleared": True}


def _d_objects_list(params, scene):
    """List all objects in scene (id + name + type). Honors optional name_contains filter."""
    name_contains = params.get("name_contains")
    out = []
    mv = scene.model_viewer()
    for oid in mv.get_objects():
        try:
            name = mv.get_object_name(oid)
        except Exception:
            name = None
        if name_contains and (name is None or name_contains not in name):
            continue
        try:
            type_name = mv.get_object_type_name(oid)
        except Exception:
            type_name = None
        out.append({"id": _id_str(oid), "name": name, "type": type_name})
    return {"objects": out, "count": len(out)}


# ============================================================================
# Layers / keyframes
# ============================================================================


def _d_layers_list(params, scene):
    """List animation layers — id + obj count + key count summary."""
    lv = scene.layers_viewer()
    layers = []
    try:
        layer_ids = list(lv.all_layer_ids())
    except Exception as e:
        return {"layers": [], "error": f"all_layer_ids() failed: {e}"}

    for lid in layer_ids:
        info = {"id": _id_str(lid)}
        try:
            layer = lv.layer(lid)
            try:
                # header is a property (csc.layers.Header); .name is a str property
                h = layer.header
                n = getattr(h, "name", None)
                if n is not None:
                    info["name"] = str(n)
            except Exception:
                pass
            # 2026.2: obj_ids / is_visible / is_locked are properties, not
            # methods (csc.layers.Layer.obj_ids, .is_visible, .is_locked).
            try:
                info["obj_id_count"] = len(layer.obj_ids)
            except Exception:
                pass
            try:
                info["key_frame_count"] = len(list(layer.key_frame_indices()))
            except Exception:
                pass
            try:
                info["is_visible"] = layer.is_visible
            except Exception:
                pass
            try:
                info["is_locked"] = layer.is_locked
            except Exception:
                pass
        except Exception as e:
            info["error"] = str(e)
        layers.append(info)
    return {
        "layers": layers,
        "count": len(layers),
        "frames_count": _safe_call(lambda: lv.frames_count()),
    }


def _d_keyframes_get(params, scene):
    """Get keyframe frame indices for a single layer."""
    layer_id_str = params.get("layer_id")
    frame_start = int(params.get("frame_start", -1))
    frame_end = int(params.get("frame_end", -1))

    lv = scene.layers_viewer()
    # We don't have a clean str->LayerId reverse — caller must pass an id we can find.
    # Strategy: enumerate layer ids, match by stringified id.
    target = None
    for lid in lv.all_layer_ids():
        if _id_str(lid) == layer_id_str:
            target = lid
            break
    if target is None:
        raise ValueError(f"layer_id not found: {layer_id_str!r}")

    layer = lv.layer(target)
    indices = list(layer.key_frame_indices())
    if frame_start >= 0 and frame_end >= 0:
        indices = [f for f in indices if frame_start <= f <= frame_end]
    return {
        "layer_id": layer_id_str,
        "key_frame_indices": indices,
        "count": len(indices),
    }


def _d_keyframe_set(params, scene):
    """Set a controller's position or rotation at a frame.

    Implementation derived from go_to_origin.py (scene.modify_update +
    update.get_object_by_id(obj_id).root_group().node_deep("Position")
    .set_value(val, frame) + scene_updater.run_update(actuals, frame)).

    Params:
      controller_id: str (object name OR uuid string)
      frame: int
      transform: {"position": [x, y, z]} and/or {"rotation": [qx, qy, qz, qw]}
          — the envelope the MCP tool layer sends (set_controller_position /
          set_controller_rotation)
      position: [x, y, z]  (legacy flat form, still accepted)
      rotation_quat: [qx, qy, qz, qw]  (legacy flat form, still accepted)
      local: bool (default True — use "Local Position"/"Local Rotation" instead of world)
    """
    import csc

    controller = params.get("controller_id")
    frame = int(params["frame"])
    # The MCP tool layer forwards both channels as {"transform": {...}}; the
    # legacy flat position/rotation_quat keys stay accepted for old clients.
    transform = params.get("transform")
    if not isinstance(transform, dict):
        transform = {}
    position = params.get("position", transform.get("position"))
    rotation_quat = params.get("rotation_quat", transform.get("rotation"))
    use_local = params.get("local", True)

    if not controller:
        raise ValueError("controller_id is required")
    if position is None and rotation_quat is None:
        raise ValueError("at least one of position / rotation_quat is required")

    # Resolve controller name -> ObjectId. Allow either name or stringified id.
    obj_id = _find_obj_by_name(scene, controller)
    if obj_id is None:
        # Try matching by id string.
        mv = scene.model_viewer()
        for oid in mv.get_objects():
            if _id_str(oid) == controller:
                obj_id = oid
                break
    if obj_id is None:
        raise ValueError(f"controller not found by name or id: {controller!r}")

    pos_node_name = "Local Position" if use_local else "Position"
    rot_node_name = "Local Rotation" if use_local else "Rotation"

    # Step 1: Extend animation data to include the target frame.
    # This must happen in a modify_with_session context — mixing layers_editor
    # operations inside modify_update corrupts the data buffers.
    # set_fixed_interpolation_or_key_if_need creates a layer keyframe AND extends
    # the per-attribute data arrays to cover the target frame.
    _ext_err = {"value": None}

    def _extend_mod(model, update, sc, session):
        try:
            le = model.layers_editor()
            for _lid in list(scene.layers_viewer().all_layer_ids()):
                try:
                    le.set_fixed_interpolation_or_key_if_need(_lid, frame, True)
                except Exception:
                    pass
        except Exception as e:
            _ext_err["value"] = str(e)

    _checked_modify(
        scene, "marionette-mcp: extend animation for keyframe", _extend_mod, session=True
    )

    actuals_acc = []
    applied = {"position": False, "rotation": False, "frame": frame}
    if _ext_err["value"]:
        applied["extend_warning"] = _ext_err["value"]

    def mod(model, update, scene_updater):
        actuals = set()
        try:
            node = update.get_object_by_id(obj_id).root_group()
        except Exception as e:
            applied["error"] = f"get_object_by_id failed: {e}"
            return

        if position is not None:
            try:
                pos_attr = node.node_deep(pos_node_name)
                if pos_attr is None:
                    applied["position_error"] = f"node {pos_node_name!r} not on {controller!r}"
                else:
                    # Write an explicit 3-vector. csc.update.RegularData.set_value
                    # accepts np.float32[3,1] or a 3-sequence; adding a list to the
                    # array returned by value() broadcasts to (3,3) and corrupts it.
                    new_pos = [float(position[0]), float(position[1]), float(position[2])]
                    pos_attr.set_value(new_pos, frame)
                    actuals.add(pos_attr.data_id())
                    applied["position"] = True
                    applied["position_new"] = _vec_to_list(new_pos)
            except Exception as e:
                applied["position_error"] = f"{type(e).__name__}: {e}"

        if rotation_quat is not None:
            try:
                rot_attr = node.node_deep(rot_node_name)
                if rot_attr is None:
                    applied["rotation_error"] = f"node {rot_node_name!r} not on {controller!r}"
                else:
                    qx, qy, qz, qw = (float(x) for x in rotation_quat)
                    # csc.math.Rotation.from_quaternion(w, x, y, z) — no
                    # quaternion→Euler→Rotation round-trip (and no gimbal cases).
                    rot_val = csc.math.Rotation.from_quaternion(qw, qx, qy, qz)
                    rot_attr.set_value(rot_val, frame)
                    actuals.add(rot_attr.data_id())
                    applied["rotation"] = True
            except Exception as e:
                applied["rotation_error"] = f"{type(e).__name__}: {e}"

        actuals_acc.extend(actuals)
        if actuals:
            try:
                scene_updater.run_update(actuals, frame)
            except Exception as e:
                applied["run_update_error"] = f"{type(e).__name__}: {e}"

    _checked_modify(scene, "marionette-mcp: set keyframe", mod, update=True)
    errors = [
        applied[key]
        for key in ("error", "position_error", "rotation_error", "run_update_error")
        if key in applied
    ]
    if errors:
        raise RuntimeError("; ".join(str(err) for err in errors))
    return {
        "controller": controller,
        "obj_id": _id_str(obj_id),
        "applied": applied,
        "attrs_updated": len(actuals_acc),
    }


# ============================================================================
# AutoPosing / AutoPhysics
# ============================================================================


def _d_autopose_run(params, scene):
    """Wrap AutoPosingTool.AutoPosing action."""
    import csc

    app = csc.app.get_application()
    am = app.get_action_manager()
    am.call_action("AutoPosingTool.AutoPosing")
    return {"invoked": "AutoPosingTool.AutoPosing"}


def _d_autophysics_run(params, scene):
    """Request the native snap action without inventing a completion signal."""
    import csc

    app = csc.app.get_application()
    am = app.get_action_manager()
    am.call_action("AutoPhysicsTool.Snap to Auto Physics")
    return {
        "invoked": "AutoPhysicsTool.Snap to Auto Physics",
        "status": "requested",
        "converged": None,
        "completion_verified": False,
        "legacy_timeout_ignored": True,
        "note": (
            "The native action exposes no completion signal. Unchanged key counts do not "
            "prove solver convergence. Inspect native feedback and resulting motion; "
            "sample_motion can measure transforms but cannot certify physical balance."
        ),
    }


def _d_telemetry_read(params, scene):
    """Read controller position+rotation at given frames using csc.update.

    Implementation derived from go_to_origin.py (update.get_object_by_id(...)
    .root_group().node_deep("Local Position").value(frame)).

    Params:
      controller_ids: list[str]  (object names or stringified ObjectIds)
      frames: list[int]
      local: bool (default True — read "Local Position"/"Local Rotation")

    Returns:
      telemetry[controller_name][frame] = {position: [x,y,z], rotation: [qx,qy,qz,qw]}
    """
    controller_ids = params.get("controller_ids", [])
    frames = params.get("frames", [])
    use_local = params.get("local", True)
    if not isinstance(controller_ids, list) or not isinstance(frames, list):
        raise ValueError("controller_ids and frames must be lists")

    # Resolve names/ids → ObjectId.
    resolved = []  # list of (name_or_id_str, ObjectId or None)
    mv = scene.model_viewer()
    name_index = {}
    id_index = {}
    for oid in mv.get_objects():
        try:
            name_index[mv.get_object_name(oid)] = oid
        except Exception:
            pass
        id_index[_id_str(oid)] = oid

    for c in controller_ids:
        oid = name_index.get(c) or id_index.get(c)
        resolved.append((c, oid))

    pos_node_name = "Local Position" if use_local else "Position"
    rot_node_name = "Local Rotation" if use_local else "Rotation"

    telemetry = {}
    missing = []
    spaces = {}

    def mod(model, update, scene_updater):
        for label, oid in resolved:
            if oid is None:
                missing.append(label)
                continue
            try:
                node = update.get_object_by_id(oid).root_group()
            except Exception as e:
                telemetry[label] = {"error": f"get_object_by_id: {e}"}
                continue
            pos_attr = node.node_deep(pos_node_name)
            rot_attr = node.node_deep(rot_node_name)
            spaces[label] = "local" if use_local else "world"
            if use_local and pos_attr is None and rot_attr is None:
                # Point controllers (hand_MainPoint_r, ...) have no local channel: an
                # empty answer reads as "nothing moved", so fall back to world values.
                pos_attr = node.node_deep("Position")
                rot_attr = node.node_deep("Rotation")
                spaces[label] = "world"
            per_frame = {}
            for f in frames:
                entry = {}
                if pos_attr is not None:
                    try:
                        v = pos_attr.value(int(f))
                        entry["position"] = _vec_to_list(v)
                        if entry["position"] is None:
                            entry["position_repr"] = _safe_repr(v)
                    except Exception as e:
                        entry["position_error"] = str(e)
                if rot_attr is not None:
                    try:
                        r = rot_attr.value(int(f))
                        try:
                            q = r.to_quaternion()
                            # csc.math.Quaternion exposes .x()/.y()/.z()/.w() as methods
                            entry["rotation"] = [
                                float(q.x() if callable(q.x) else q.x),
                                float(q.y() if callable(q.y) else q.y),
                                float(q.z() if callable(q.z) else q.z),
                                float(q.w() if callable(q.w) else q.w),
                            ]
                        except Exception:
                            # Fallback: convert via euler
                            try:
                                e_ang = r.to_euler_angles()
                                entry["rotation_euler"] = _vec_to_list(e_ang) or [
                                    float(e_ang[0]),
                                    float(e_ang[1]),
                                    float(e_ang[2]),
                                ]
                            except Exception:
                                entry["rotation_repr"] = _safe_repr(r)
                    except Exception as e:
                        entry["rotation_error"] = str(e)
                per_frame[str(f)] = entry
            telemetry[label] = per_frame

    _checked_modify(scene, "marionette-mcp: read telemetry", mod, update=True)
    return {
        "telemetry": telemetry,
        "frames": frames,
        "missing": missing,
        "node_names": [pos_node_name, rot_node_name],
        "spaces": spaces,
    }


# ============================================================================
# FBX I/O
# ============================================================================


def _fbx_loader_and_settings(scope="scene"):
    """Get the FbxSceneLoader's loader + return configured FbxSettings.

    Pattern from Cascadeur's bundled quick_export and export_to_roblox scripts:
        loader_tool = app.get_tools_manager().get_tool('FbxSceneLoader')
        loader = loader_tool.get_fbx_loader(scene)
    """
    import csc
    from csc import fbx

    app = csc.app.get_application()
    scene_pr = app.get_scene_manager().current_scene()
    loader_tool = app.get_tools_manager().get_tool("FbxSceneLoader")
    loader = loader_tool.get_fbx_loader(scene_pr)
    settings = fbx.FbxSettings()
    settings.mode = fbx.FbxSettingsMode.Binary
    settings.up_axis = fbx.FbxSettingsAxis.Y
    settings.bake_animation = True
    settings.apply_euler_filter = True
    loader.set_settings(settings)
    return loader, settings


def _d_fbx_export(params, scene):
    """Export the entire scene to FBX without a dialog.

    Path must be absolute. Uses csc.fbx.FbxLoader.export_all_objects which
    is the canonical Cascadeur dialog-free entry point.
    """
    import os

    path = params.get("path")
    if not isinstance(path, str) or not path:
        raise ValueError("'path' must be a non-empty string")
    if not os.path.isabs(path):
        raise ValueError(f"'path' must be absolute: {path!r}")
    # Make sure target dir exists (FbxLoader errors out if it doesn't).
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    except Exception:
        pass

    # Normalize path separators — FbxLoader is finicky on Windows.
    normalized = path.replace("\\", "/")

    loader, settings = _fbx_loader_and_settings()
    loader.export_all_objects(normalized)

    # Verify the file appeared (FbxLoader silently no-ops on some error paths).
    exists = os.path.exists(normalized)
    size = os.path.getsize(normalized) if exists else 0
    return {
        "path": normalized,
        "exists": exists,
        "size_bytes": size,
        "settings": {
            "mode": "Binary",
            "up_axis": "Y",
            "bake_animation": True,
            "apply_euler_filter": True,
        },
    }


def _d_fbx_import(params, scene):
    """Import an FBX file into the current scene without a dialog."""
    import os

    path = params.get("path")
    if not isinstance(path, str) or not path:
        raise ValueError("'path' must be a non-empty string")
    if not os.path.exists(path):
        raise ValueError(f"FBX file not found: {path!r}")
    normalized = path.replace("\\", "/")
    loader, _ = _fbx_loader_and_settings()
    # FbxLoader.import_scene loads the whole file as a new scene.
    # For animation-only import into the current scene, use import_animation.
    target = params.get("target", "scene")  # "scene" | "animation"
    if target == "animation":
        loader.import_animation(normalized)
    else:
        loader.import_scene(normalized)
    return {"path": normalized, "target": target, "imported": True}


# ============================================================================
# Frame / playhead
# ============================================================================


def _d_frame_get(params, scene):
    return {"current_frame": scene.get_current_frame()}


def _d_frame_set(params, scene):
    """Move the playhead.

    Live-verified on 2026.2.3: a direct ``csc.domain.Scene.set_current_frame(int)``
    call on the main thread moves the playhead and reads back immediately. The
    2025.3-era "must be inside modify_update_with_session" workaround is stale —
    in 2026.2 it returned success while doing nothing.
    """
    frame = int(params["frame"])
    scene.set_current_frame(frame)  # csc.domain.Scene.set_current_frame(frame) -> None
    return {"requested": frame, "current_frame": scene.get_current_frame()}


# ============================================================================
# Scene file I/O (save / load / new)
# ============================================================================


def _d_save_scene(params, scene):
    """Save the current scene to ``path``.

    Live-verified on 2026.2.3: ``csc.view.Scene.save(path)`` is what actually
    writes the .casc file. ``DataSourceManager.save_scene_as`` and the
    callback-based ``save_scene`` return without writing anything, so they are
    kept only as fallbacks. The client polls for the file, since a large scene can
    take a moment to hit disk.
    """
    import csc

    path = params.get("path")
    if not isinstance(path, str) or not path:
        raise ValueError("'path' must be a non-empty string")
    normalized = path.replace("\\", "/")
    try:
        os.makedirs(os.path.dirname(normalized), exist_ok=True)
    except Exception:
        pass

    app = csc.app.get_application()
    dsm = app.get_data_source_manager()
    view_scene = app.current_scene()

    last_err = None
    method = None
    for label, attempt in (
        ("view.Scene.save", lambda: view_scene.save(normalized)),
        (
            "DataSourceManager.save_scene_as",
            lambda: dsm.save_scene_as(view_scene, normalized),
        ),
    ):
        try:
            attempt()
            method = label
            last_err = None
            break
        except Exception as exc:  # noqa: BLE001 - report which shape failed
            last_err = f"{label}: {type(exc).__name__}: {exc}"

    if method is None:
        raise RuntimeError(f"could not save the scene: {last_err}")

    exists = os.path.exists(normalized)
    return {
        "path": normalized,
        "method": method,
        "exists": exists,
        "size_bytes": os.path.getsize(normalized) if exists else 0,
        "saved": True,
        "save_pending": not exists,
    }


def _d_load_scene(params, scene):
    """Open a .casc file via DataSourceManager.load_scene.

    Verified stub: ``csc.app.DataSourceManager.load_scene(str) -> bool``. The
    ``open_scene`` fallback never existed and was removed.
    """
    import csc

    path = params.get("path")
    if not isinstance(path, str) or not path:
        raise ValueError("'path' must be a non-empty string")
    if not os.path.exists(path):
        raise ValueError(f"scene file not found: {path!r}")
    normalized = path.replace("\\", "/")

    app = csc.app.get_application()
    dsm = app.get_data_source_manager()
    loaded = dsm.load_scene(normalized)
    if loaded is False:
        raise RuntimeError(f"Cascadeur refused to load {normalized!r}")
    return {
        "path": normalized,
        "loaded": True,
        "method": "DataSourceManager.load_scene",
    }


def _d_new_scene(params, scene):
    """Create a fresh empty scene via SceneManager.create_application_scene.

    Verified stubs: ``csc.app.SceneManager.create_application_scene() ->
    csc.view.Scene`` and ``set_current_scene(csc.view.Scene)``. The
    ``create_scene`` / ``new_scene`` fallbacks never existed and were removed.
    """
    import csc

    app = csc.app.get_application()
    sm = app.get_scene_manager()
    view_scene = sm.create_application_scene()
    if view_scene is None:
        raise RuntimeError("SceneManager.create_application_scene() returned None")
    sm.set_current_scene(view_scene)
    return {"created": True, "method": "SceneManager.create_application_scene"}


# ============================================================================
# Object hierarchy + transforms
# ============================================================================


def _d_object_hierarchy(params, scene):
    """Walk the scene hierarchy (parent + children) per object.

    In 2026.2 the parent link lives in the object's ``Basic`` behaviour;
    ModelViewer has no parent/children getters. Verified stubs:
      * csc.model.BehaviourViewer.get_behaviour_by_name(ObjectId, str) -> BehaviourId
      * csc.model.BehaviourViewer.get_behaviour_object(BehaviourId, str) -> ObjectId
      * csc.model.BehaviourViewer.get_children(ObjectId) -> list[BehaviourId]
      * csc.model.BehaviourViewer.get_behaviour_owner(BehaviourId) -> ObjectId
      * csc.model.ObjectId.is_null()
    """
    mv = scene.model_viewer()
    bv = mv.behaviour_viewer()
    out = []
    for oid in mv.get_objects():
        entry = {"id": _id_str(oid)}
        try:
            entry["name"] = mv.get_object_name(oid)
        except Exception:
            entry["name"] = None
        try:
            entry["type"] = mv.get_object_type_name(oid)
        except Exception:
            entry["type"] = None
        entry["parent_id"] = None
        try:
            basic = bv.get_behaviour_by_name(oid, "Basic")
            parent_id = bv.get_behaviour_object(basic, "parent")
            if parent_id is not None and not parent_id.is_null():
                entry["parent_id"] = _id_str(parent_id)
        except Exception:
            pass
        entry["children_ids"] = []
        try:
            children = []
            for behaviour_id in bv.get_children(oid):
                child_id = bv.get_behaviour_owner(behaviour_id)
                if child_id is not None and not child_id.is_null():
                    children.append(_id_str(child_id))
            entry["children_ids"] = children
        except Exception:
            pass
        out.append(entry)
    return {"objects": out, "count": len(out)}


def _d_object_transform_get(params, scene):
    """Read Position+Rotation+Scale on one object at a given frame.

    Variant of telemetry_read for a single object with all three transforms.
    """
    name = params.get("object_name")
    frame = int(params.get("frame", 0))
    use_local = params.get("local", True)
    if not name:
        raise ValueError("'object_name' is required")

    obj_id = _find_obj_by_name(scene, name)
    if obj_id is None:
        raise ValueError(f"object not found: {name!r}")

    pos_name = "Local Position" if use_local else "Position"
    rot_name = "Local Rotation" if use_local else "Rotation"
    scale_name = "Local Scale" if use_local else "Scale"

    out = {"object": name, "frame": frame}

    def mod(model, update, scene_updater):
        try:
            node = update.get_object_by_id(obj_id).root_group()
        except Exception as e:
            out["error"] = f"get_object_by_id: {e}"
            return
        for label, node_name in (
            ("position", pos_name),
            ("rotation", rot_name),
            ("scale", scale_name),
        ):
            try:
                attr = node.node_deep(node_name)
                if attr is None:
                    out[label] = None
                    continue
                v = attr.value(frame)
                if label == "rotation":
                    # csc.math.Rotation — not a plain Vec3, needs special handling.
                    try:
                        q = v.to_quaternion()
                        # csc.math.Quaternion exposes .x()/.y()/.z()/.w() as methods
                        out[label] = [
                            float(q.x() if callable(q.x) else q.x),
                            float(q.y() if callable(q.y) else q.y),
                            float(q.z() if callable(q.z) else q.z),
                            float(q.w() if callable(q.w) else q.w),
                        ]
                    except Exception:
                        try:
                            e_ang = v.to_euler_angles()
                            out[label + "_euler"] = _vec_to_list(e_ang) or [
                                float(e_ang[0]),
                                float(e_ang[1]),
                                float(e_ang[2]),
                            ]
                        except Exception:
                            out[label + "_repr"] = _safe_repr(v)
                else:
                    listed = _vec_to_list(v)
                    if listed is not None:
                        out[label] = listed
                    else:
                        out[label + "_repr"] = _safe_repr(v)
            except Exception as e:
                out[label + "_error"] = f"{type(e).__name__}: {e}"

    _checked_modify(scene, "marionette-mcp: read transform", mod, update=True)
    return out


def _d_motion_sample(params, scene):
    """Batch evaluated transform reads through one update context, with no playhead edit."""
    names = params.get("object_names")
    if not isinstance(names, list) or not 1 <= len(names) <= 32:
        raise ValueError("object_names must contain 1 to 32 exact object names")
    if any(not isinstance(name, str) or not name.strip() for name in names):
        raise ValueError("object_names must contain non-empty strings")
    if len(set(names)) != len(names):
        raise ValueError("object_names must not contain duplicates")
    values = [params.get("frame_start"), params.get("frame_end"), params.get("frame_step", 1)]
    if any(isinstance(v, bool) or not isinstance(v, int) for v in values):
        raise ValueError("frame_start, frame_end and frame_step must be integers")
    start, end, step = values
    if start < 0 or end < start or step < 1:
        raise ValueError("Require 0 <= frame_start <= frame_end and frame_step >= 1")
    count = (end - start) // step + 1
    if count * len(names) > 2048:
        raise ValueError(
            "At most 2048 object/frame samples; increase frame_step or reduce the range"
        )
    local = params.get("local", False)
    if not isinstance(local, bool):
        raise ValueError("local must be a boolean")
    mv = scene.model_viewer()
    matches = {name: [] for name in names}
    for oid in mv.get_objects():
        name = mv.get_object_name(oid)
        if name in matches:
            matches[name].append(oid)
    for name, ids in matches.items():
        if len(ids) != 1:
            raise ValueError(f"Expected one exact object named {name!r}; found {len(ids)}")
    original_frame = scene.get_current_frame()
    result = {
        "coordinate_space": "local" if local else "evaluated",
        "position_units": "native_scene_units",
        "rotation_order": "xyzw",
        "frame_start": start,
        "frame_end": end,
        "frame_step": step,
        "frames": [],
        "unavailable_channels": {},
    }
    prefix = "Local " if local else ""

    def read_transforms(model, update, scene_updater):
        nodes = {}
        for name in names:
            root = update.get_object_by_id(matches[name][0]).root_group()
            nodes[name] = {
                label: root.node_deep(prefix + channel)
                for label, channel in [
                    ("position", "Position"),
                    ("rotation", "Rotation"),
                    ("scale", "Scale"),
                ]
            }
            if nodes[name]["position"] is None:
                raise ValueError(
                    f"{name!r} has no {prefix}Position channel; inspect its attributes"
                )
        for frame in range(start, end + 1, step):
            row = {"frame": frame, "objects": {}}
            for name in names:
                transform = {}
                missing = []
                for label, node in nodes[name].items():
                    if node is None:
                        transform[label] = None
                        missing.append(label)
                        continue
                    value = node.value(frame)
                    if label == "rotation":
                        q = value.to_quaternion()
                        transform[label] = [
                            float(getattr(q, c)() if callable(getattr(q, c)) else getattr(q, c))
                            for c in "xyzw"
                        ]
                    else:
                        transform[label] = _vec_to_list(value)
                    if transform[label] is None:
                        raise ValueError(f"Cannot read {label} for {name!r} at frame {frame}")
                if missing:
                    result["unavailable_channels"][name] = missing
                row["objects"][name] = transform
            result["frames"].append(row)

    failures = []

    def read(model, update, scene_updater):
        try:
            read_transforms(model, update, scene_updater)
        except Exception as error:
            # Cascadeur swallows callback exceptions. Preserve the useful error
            # outside this read-only update context instead of returning a generic rejection.
            failures.append(error)

    _checked_modify(scene, "marionette-mcp: sample motion", read, update=True)
    if failures:
        raise ValueError(f"Motion sampling failed: {failures[0]}") from failures[0]
    result["sample_count"] = count * len(names)
    result["playhead_unchanged"] = scene.get_current_frame() == original_frame
    if not result["playhead_unchanged"]:
        scene.set_current_frame(original_frame)
        raise RuntimeError(
            "Motion sampling unexpectedly changed the playhead; original frame restored"
        )
    return result


def _d_object_attributes_list(params, scene):
    """List all attribute node names on an object's root_group.

    Helps the LLM discover what's settable on a controller without guessing
    ("Local Position", "Local Rotation", "Local Scale", IK weights, etc.).
    """
    name = params.get("object_name")
    if not name:
        raise ValueError("'object_name' is required")
    obj_id = _find_obj_by_name(scene, name)
    if obj_id is None:
        raise ValueError(f"object not found: {name!r}")

    out = {"object": name, "attributes": []}

    def mod(model, update, scene_updater):
        try:
            root = update.get_object_by_id(obj_id).root_group()
        except Exception as e:
            out["error"] = f"get_object_by_id: {e}"
            return
        attrs = []
        # First: flat nodes() if available.
        try:
            for n in root.nodes():
                try:
                    attrs.append({"name": n.full_name()})
                except Exception:
                    try:
                        attrs.append({"name": n.name()})
                    except Exception:
                        attrs.append({"repr": _safe_repr(n)})
        except Exception:
            pass
        # csc.update.Group.nodes() returns the direct child nodes; there is no
        # children() walker on the update graph (the old fallback never existed).
        out["attributes"] = attrs
        out["count"] = len(attrs)

    _checked_modify(scene, "marionette-mcp: read attributes", mod, update=True)
    return out


# ============================================================================
# Layer ops
# ============================================================================


def _resolve_layer(scene, layer_id_str):
    """Find (LayerId, Layer) by stringified id, or (None, None)."""
    lv = scene.layers_viewer()
    for lid in lv.all_layer_ids():
        if _id_str(lid) == layer_id_str:
            return lid, lv.layer(lid)
    return None, None


def _d_layer_visible_set(params, scene):
    """Toggle layer visibility via layers_editor (or layer.set_visible fallback)."""
    layer_id_str = params.get("layer_id")
    visible = bool(params.get("visible", True))
    if not layer_id_str:
        raise ValueError("'layer_id' is required")
    lid, _ = _resolve_layer(scene, layer_id_str)
    if lid is None:
        raise ValueError(f"layer_id not found: {layer_id_str!r}")

    def mod(model, update, sc, session):
        # csc.model.ModelEditor.layers_editor() -> csc.layers.Editor
        editor = model.layers_editor()
        # csc.layers.Editor.set_visible_for_layer(is_v: bool, id: csc.Guid)
        editor.set_visible_for_layer(visible, lid)

    _checked_modify(scene, "marionette-mcp: set layer visible", mod, session=True)
    return {
        "layer_id": layer_id_str,
        "visible": visible,
        "method": "set_visible_for_layer",
    }


def _d_layer_locked_set(params, scene):
    """Toggle layer lock via layers_editor (or layer.set_locked fallback)."""
    layer_id_str = params.get("layer_id")
    locked = bool(params.get("locked", True))
    if not layer_id_str:
        raise ValueError("'layer_id' is required")
    lid, _ = _resolve_layer(scene, layer_id_str)
    if lid is None:
        raise ValueError(f"layer_id not found: {layer_id_str!r}")

    def mod(model, update, sc, session):
        # csc.model.ModelEditor.layers_editor() -> csc.layers.Editor
        editor = model.layers_editor()
        # csc.layers.Editor.set_locked_for_layer(is_l: bool, id: csc.Guid)
        editor.set_locked_for_layer(locked, lid)

    _checked_modify(scene, "marionette-mcp: set layer locked", mod, session=True)
    return {
        "layer_id": layer_id_str,
        "locked": locked,
        "method": "set_locked_for_layer",
    }


# ============================================================================
# Object edit (delete / duplicate)
# ============================================================================


def _d_object_delete(params, scene):
    """Delete an object by name via the 2026.2 model editor.

    Verified stubs:
      * csc.model.ModelEditor.delete_objects(set[ObjectId], close_connections=True)
      * csc.domain.SceneUpdater.generate_update()
      * csc.domain.SceneUpdater.run_update(set[csc.model.DataId], frame)
    ``session.model_editor()`` and the ``Scene.Edit.Delete`` action IDs never
    existed and were removed rather than guessed at.
    """
    name = params.get("object_name")
    if not name:
        raise ValueError("'object_name' is required")
    obj_id = _find_obj_by_name(scene, name)
    if obj_id is None:
        raise ValueError(f"object not found: {name!r}")

    def mod(model, update, scene_updater):
        # csc.model.ModelEditor.delete_objects(set[csc.model.ObjectId], close_connections=True)
        model.delete_objects({obj_id})
        frame = scene.get_current_frame()
        # csc.domain.SceneUpdater.generate_update() / run_update(set[csc.model.DataId], frame)
        scene_updater.generate_update()
        scene_updater.run_update(set(), frame)

    _checked_modify(scene, "marionette-mcp: delete object", mod, update=True)
    return {
        "deleted": name,
        "obj_id": _id_str(obj_id),
        "method": "ModelEditor.delete_objects",
    }


_PENDING_DUPLICATE: dict[str, list] = {}


def _d_object_duplicate(params, scene):
    """Stage 1 of duplicate: select the source object.

    Cascadeur's bundled ``commands/copy_paste_objects/duplicate.py`` operates on the
    current selection, and on 2026.2.3 a selection made in the same dispatch is not
    visible to the command yet. The MCP tool therefore issues this dispatch first and
    runs the command in the paired ``object_duplicate_finish`` dispatch — the same
    two-step sequence that was live-verified as the workaround.
    """
    name = params.get("object_name")
    if not name:
        raise ValueError("'object_name' is required")
    obj_id = _find_obj_by_name(scene, name)
    if obj_id is None:
        raise ValueError(f"object not found: {name!r}")

    previous_ids = []
    try:
        previous_ids = _selected_obj_ids(scene)
    except Exception:
        previous_ids = []
    _PENDING_DUPLICATE[name] = previous_ids

    def mod(model, update, sc, session):
        session.take_selector().select({obj_id}, obj_id)

    _checked_modify(scene, "marionette-mcp: select for duplicate", mod, session=True)
    return {"source": name, "source_id": _id_str(obj_id), "stage": "selected"}


def _d_object_duplicate_finish(params, scene):
    """Stage 2 of duplicate: run Cascadeur's bundled duplicate command."""
    import csc

    name = params.get("object_name")
    if not name:
        raise ValueError("'object_name' is required")
    obj_id = _find_obj_by_name(scene, name)
    if obj_id is None:
        raise ValueError(f"object not found: {name!r}")

    previous_ids = _PENDING_DUPLICATE.pop(name, [])
    mv = scene.model_viewer()

    selected_count = 0
    try:
        selected_count = len(_selected_obj_ids(scene))
    except Exception:
        pass

    before_ids = set()
    try:
        before_ids = set(mv.get_objects())
    except Exception:
        pass

    try:
        import commands.copy_paste_objects.duplicate as duplicate_command
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            f"could not import Cascadeur's bundled duplicate command: {exc}"
        ) from exc

    duplicate_command.run(scene)

    created_ids = []
    try:
        created_ids = [oid for oid in mv.get_objects() if oid not in before_ids]
    except Exception:
        pass
    if not created_ids:
        raise RuntimeError(
            "Cascadeur's duplicate command did not create an object "
            f"(selection_count_in_finish={selected_count})"
        )

    try:

        def _restore_selection(model, update, sc, session):
            focus = previous_ids[0] if previous_ids else csc.model.ObjectId.null()
            session.take_selector().select(set(previous_ids), focus)

        _checked_modify(
            scene, "marionette-mcp: restore selection", _restore_selection, session=True
        )
    except Exception:
        pass

    new_objects = []
    for oid in created_ids:
        try:
            new_objects.append({"id": _id_str(oid), "name": mv.get_object_name(oid)})
        except Exception:
            new_objects.append({"id": _id_str(oid)})
    return {
        "source": name,
        "source_id": _id_str(obj_id),
        "new_objects": new_objects,
        "method": "commands.copy_paste_objects.duplicate",
    }


# ============================================================================
# Viewport screenshot
# ============================================================================


def _d_viewport_screenshot(params, scene):
    """Capture the 3D viewport to a PNG via csc.tools.RenderToFile.

    Verified 2026.2 stub: ``csc.tools.RenderToFile.take_image(
    scene_view: csc.view.Scene, render_parameters: csc.tools.RenderParameters,
    file_name: str)``. The old 1-argument call and the unverified
    ``Viewport.*`` action fallbacks were removed.
    """
    import csc

    path = params.get("path")
    if not isinstance(path, str) or not path:
        import tempfile

        path = os.path.join(tempfile.gettempdir(), f"marionette_screenshot_{int(time.time())}.png")
    normalized = path.replace("\\", "/")
    try:
        os.makedirs(os.path.dirname(normalized), exist_ok=True)
    except Exception:
        pass

    app = csc.app.get_application()
    # csc.tools.RenderParameters has width / height / samples attributes.
    render_parameters = csc.tools.RenderParameters()
    render_parameters.width = int(params.get("width") or 1920)
    render_parameters.height = int(params.get("height") or 1080)
    render_parameters.samples = int(params.get("samples") or 1)
    view_scene = app.current_scene()  # csc.app.Application.current_scene() -> csc.view.Scene
    tool = app.get_tools_manager().get_tool("RenderToFile")  # csc.app.ToolsManager.get_tool
    tool.take_image(view_scene, render_parameters, normalized)
    # Cascadeur renders asynchronously: the PNG lands on a later frame (~150 ms in
    # the 2026.2.3 sample scene). Report the render as started and let the MCP
    # tool layer poll for the file instead of blocking the main thread here.
    exists = os.path.exists(normalized)
    return {
        "path": normalized,
        "exists": exists,
        "size_bytes": os.path.getsize(normalized) if exists else 0,
        "render_started": True,
        "method": "RenderToFile.take_image",
    }


# ============================================================================
# Layer create / delete + animation utilities
# ============================================================================


def _d_layer_add(params, scene):
    """Create a new animation layer. Pattern from common/layers_operation.py.

    Params:
      name: str (required)
      parent_id: str (optional, stringified parent LayerId)
    """
    import csc

    name = params.get("name")
    if not name:
        raise ValueError("'name' is required")
    parent_str = params.get("parent_id")

    out = {"name": name}

    def mod(model, update, sc, session):
        # csc.model.ModelEditor.layers_editor() -> csc.layers.Editor
        editor = model.layers_editor()
        # Resolve parent: stringified layer id match, else the layers root.
        parent_id = None
        if parent_str:
            for lid in scene.layers_viewer().all_layer_ids():
                if _id_str(lid) == parent_str:
                    parent_id = lid
                    break
            if parent_id is None:
                out["parent_warning"] = f"parent_id {parent_str!r} not found; creating at root"
        if parent_id is None:
            try:
                # csc.layers.Viewer.root_id() -> csc.Guid
                parent_id = scene.layers_viewer().root_id()
            except Exception:
                parent_id = csc.Guid.null()  # csc.Guid.null()
        # csc.layers.Editor.create_layer(name: str, parent: csc.Guid) -> csc.Guid
        new_id = editor.create_layer(name, parent_id)
        out["layer_id"] = _id_str(new_id)
        out["created"] = True

    _checked_modify(scene, "marionette-mcp: add layer", mod, session=True)
    return out


def _d_layer_delete(params, scene):
    """Delete a layer by id."""
    layer_id_str = params.get("layer_id")
    if not layer_id_str:
        raise ValueError("'layer_id' is required")
    lid, _ = _resolve_layer(scene, layer_id_str)
    if lid is None:
        raise ValueError(f"layer_id not found: {layer_id_str!r}")

    def mod(model, update, sc, session):
        # csc.layers.Editor.delete_layer(id: csc.Guid)
        model.layers_editor().delete_layer(lid)

    _checked_modify(scene, "marionette-mcp: delete layer", mod, session=True)
    return {
        "layer_id": layer_id_str,
        "deleted": True,
        "method": "delete_layer",
    }


def _d_undo(params, scene):
    """Wraps the Scene.Undo action."""
    import csc

    app = csc.app.get_application()
    app.get_action_manager().call_action("Scene.Undo")
    return {"invoked": "Scene.Undo"}


def _d_redo(params, scene):
    """Wraps the Scene.Redo action."""
    import csc

    app = csc.app.get_application()
    app.get_action_manager().call_action("Scene.Redo")
    return {"invoked": "Scene.Redo"}


def _d_selection_filter(params, scene):
    """Replace selection with objects whose names match a pattern.

    Modes:
      contains: name contains substring (default)
      prefix:   name starts with substring
      suffix:   name ends with substring
      regex:    name fully matches a regex
    """
    import re as _re

    import csc

    pattern = params.get("pattern", "")
    mode = params.get("mode", "contains")
    if not pattern:
        raise ValueError("'pattern' is required")
    if mode not in ("contains", "prefix", "suffix", "regex"):
        raise ValueError(f"'mode' must be contains/prefix/suffix/regex, got {mode!r}")

    matched_ids = []
    matched_names = []
    mv = scene.model_viewer()
    rx = _re.compile(pattern) if mode == "regex" else None
    for oid in mv.get_objects():
        try:
            name = mv.get_object_name(oid) or ""
        except Exception:
            continue
        keep = False
        if mode == "contains":
            keep = pattern in name
        elif mode == "prefix":
            keep = name.startswith(pattern)
        elif mode == "suffix":
            keep = name.endswith(pattern)
        elif mode == "regex":
            keep = rx is not None and rx.fullmatch(name) is not None
        if keep:
            matched_ids.append(oid)
            matched_names.append(name)

    focus = matched_ids[0] if matched_ids else csc.model.ObjectId.null()

    def mod(model, update, sc, session):
        session.take_selector().select(set(matched_ids), focus)

    _checked_modify(scene, "marionette-mcp: selection_filter", mod, session=True)
    return {
        "pattern": pattern,
        "mode": mode,
        "matched_count": len(matched_ids),
        "matched_names": matched_names[:50],  # cap for transport
    }


def _d_active_layer_get(params, scene):
    """Return the current timeline layer selection (id + name).

    2026.2 has no editing-active-layer API for the layers panel; keyframe writes
    always address each object's own layer. The nearest verified concept is the
    layers selection. Verified stubs:
      * csc.domain.Scene.get_layers_selector() -> csc.layers.Selector
      * csc.layers.Selector.all_included_layer_ids() / top_layer_id()
      * csc.layers.Viewer.header(id) -> csc.layers.Header (``name`` attribute)
    """
    out = {
        "active_layer_id": None,
        "active_layer_name": None,
        "layer_ids": [],
        "semantics": "timeline-layer-selection",
    }
    try:
        selector = scene.get_layers_selector()
        ids = list(selector.all_included_layer_ids())
    except Exception as e:
        out["error"] = f"layers selector unavailable: {type(e).__name__}: {e}"
        return out
    out["layer_ids"] = [_id_str(lid) for lid in ids]
    if not ids:
        return out
    try:
        active_id = selector.top_layer_id()
    except Exception:
        active_id = ids[0]
    if active_id is None or active_id.is_null():
        active_id = ids[0]
    out["active_layer_id"] = _id_str(active_id)
    try:
        lv = scene.layers_viewer()
        out["active_layer_name"] = str(lv.header(active_id).name)
    except Exception:
        pass
    return out


def _d_selection_extend(params, scene):
    """Add names to the existing selection (union)."""
    import csc

    names = params.get("object_names", [])
    if not isinstance(names, list):
        raise ValueError("'object_names' must be a list")

    # Resolve names + capture current selection.
    to_add = []
    missing = []
    for n in names:
        oid = _find_obj_by_name(scene, n)
        if oid is None:
            missing.append(n)
        else:
            to_add.append(oid)

    existing = set()
    try:
        for sid in scene.selector().selected().ids:
            if isinstance(sid, csc.model.ObjectId):
                existing.add(sid)
    except Exception:
        pass

    new_set = existing | set(to_add)
    # focus: keep the existing focus if possible, else first of the new additions
    focus = next(iter(to_add), None)
    if focus is None:
        focus = next(iter(existing), csc.model.ObjectId.null())

    def mod(model, update, sc, session):
        session.take_selector().select(new_set, focus)

    _checked_modify(scene, "marionette-mcp: selection_extend", mod, session=True)
    return {
        "added": [n for n in names if n not in missing],
        "missing": missing,
        "selection_count": len(new_set),
    }


def _d_selection_subtract(params, scene):
    """Remove names from the existing selection (difference)."""
    import csc

    names = params.get("object_names", [])
    if not isinstance(names, list):
        raise ValueError("'object_names' must be a list")

    to_remove_ids = set()
    missing = []
    for n in names:
        oid = _find_obj_by_name(scene, n)
        if oid is None:
            missing.append(n)
        else:
            to_remove_ids.add(oid)

    existing = set()
    try:
        for sid in scene.selector().selected().ids:
            if isinstance(sid, csc.model.ObjectId):
                existing.add(sid)
    except Exception:
        pass

    new_set = existing - to_remove_ids
    focus = next(iter(new_set), csc.model.ObjectId.null())

    def mod(model, update, sc, session):
        session.take_selector().select(new_set, focus)

    _checked_modify(scene, "marionette-mcp: selection_subtract", mod, session=True)
    return {
        "removed": [n for n in names if n not in missing],
        "missing": missing,
        "selection_count": len(new_set),
    }


def _d_telemetry_read_range(params, scene):
    """Bulk-read controller transforms across a frame range.

    More efficient than calling telemetry_read once per frame because we
    walk the update graph once. Returns a frames-indexed dict per controller.

    Params:
      controller_ids: list[str]
      frame_start: int
      frame_end: int (inclusive)
      step: int (default 1 — sample every Nth frame)
      local: bool (default True)
    """
    controllers = params.get("controller_ids", [])
    if not isinstance(controllers, list) or not controllers:
        raise ValueError("'controller_ids' must be a non-empty list")
    frame_start = int(params.get("frame_start", 0))
    frame_end = int(params.get("frame_end", 0))
    step = int(params.get("step", 1))
    if step < 1:
        raise ValueError("'step' must be >= 1")
    if frame_end < frame_start:
        raise ValueError("'frame_end' must be >= frame_start")
    use_local = params.get("local", True)

    frames = list(range(frame_start, frame_end + 1, step))

    # Reuse telemetry_read's resolution + read logic.
    return _d_telemetry_read(
        {"controller_ids": controllers, "frames": frames, "local": use_local},
        scene,
    )


def _d_keyframe_add(params, scene):
    """Add a keyframe on `layer_id` at `frame`.

    Uses the same `set_fixed_interpolation_or_key_if_need` path bake_range
    uses, but for a single frame.
    """
    layer_id_str = params.get("layer_id")
    frame = int(params.get("frame", 0))
    if not layer_id_str:
        raise ValueError("'layer_id' is required")
    lid, _ = _resolve_layer(scene, layer_id_str)
    if lid is None:
        raise ValueError(f"layer_id not found: {layer_id_str!r}")

    def mod(model, update, sc, session):
        # csc.layers.Editor.set_fixed_interpolation_or_key_if_need(Guid, int, bool)
        model.layers_editor().set_fixed_interpolation_or_key_if_need(lid, frame, True)

    _checked_modify(scene, "marionette-mcp: add keyframe", mod, session=True)
    return {"layer_id": layer_id_str, "frame": frame, "added": True}


def _d_keyframe_remove(params, scene):
    """Remove the keyframe at `frame` on `layer_id`.

    Pattern from commands/animation_scripts/keyframe_reduction.py:
        le.unset_section(frame, layer_id)
    """
    layer_id_str = params.get("layer_id")
    frame = int(params.get("frame", 0))
    if not layer_id_str:
        raise ValueError("'layer_id' is required")
    lid, _ = _resolve_layer(scene, layer_id_str)
    if lid is None:
        raise ValueError(f"layer_id not found: {layer_id_str!r}")

    def mod(model, update, sc, session):
        # csc.layers.Editor.unset_section(pos: int, id: csc.Guid)
        model.layers_editor().unset_section(frame, lid)

    _checked_modify(scene, "marionette-mcp: remove keyframe", mod, session=True)
    return {"layer_id": layer_id_str, "frame": frame, "removed": True}


def _d_set_controller_scale(params, scene):
    """Set a controller's Local Scale (or Scale) at a frame.

    Mirrors _d_keyframe_set but writes to the Scale node instead of
    Position/Rotation. Useful for stretchy IK or non-uniform scale targets.

    Params:
      controller_id: str
      frame: int
      scale: [sx, sy, sz]
      local: bool (default True)
    """
    controller = params.get("controller_id")
    if not controller:
        raise ValueError("controller_id is required")
    if "scale" not in params:
        raise ValueError("'scale' is required (list of 3 floats)")
    scale = params["scale"]
    frame = int(params["frame"])
    use_local = params.get("local", True)

    obj_id = _find_obj_by_name(scene, controller)
    if obj_id is None:
        mv = scene.model_viewer()
        for oid in mv.get_objects():
            if _id_str(oid) == controller:
                obj_id = oid
                break
    if obj_id is None:
        raise ValueError(f"controller not found by name or id: {controller!r}")

    scale_node_name = "Local Scale" if use_local else "Scale"
    applied = {"frame": frame}
    actuals_acc = []

    def _extend_mod_s(model, update, sc, session):
        # csc.layers.Editor.set_fixed_interpolation_or_key_if_need(Guid, int, bool)
        editor = model.layers_editor()
        for _lid in list(scene.layers_viewer().all_layer_ids()):
            try:
                editor.set_fixed_interpolation_or_key_if_need(_lid, frame, True)
            except Exception:
                pass

    _checked_modify(
        scene, "marionette-mcp: extend animation for scale", _extend_mod_s, session=True
    )

    def mod(model, update, scene_updater):
        actuals = set()
        try:
            node = update.get_object_by_id(obj_id).root_group()
        except Exception as e:
            applied["error"] = f"get_object_by_id: {e}"
            return
        try:
            attr = node.node_deep(scale_node_name)
            if attr is None:
                applied["error"] = f"node {scale_node_name!r} not on {controller!r}"
                return
            # Explicit 3-vector; see _d_keyframe_set for the broadcasting caveat.
            new_val = [float(scale[0]), float(scale[1]), float(scale[2])]
            attr.set_value(new_val, frame)
            actuals.add(attr.data_id())
            applied["scale_new"] = _vec_to_list(new_val)
            applied["scale_set"] = True
        except Exception as e:
            applied["error"] = f"{type(e).__name__}: {e}"
        actuals_acc.extend(actuals)
        if actuals:
            try:
                scene_updater.run_update(actuals, frame)
            except Exception as e:
                applied["run_update_error"] = f"{type(e).__name__}: {e}"

    _checked_modify(scene, "marionette-mcp: set scale", mod, update=True)
    errors = [applied[key] for key in ("error", "run_update_error") if key in applied]
    if errors:
        raise RuntimeError("; ".join(str(err) for err in errors))
    return {
        "controller": controller,
        "obj_id": _id_str(obj_id),
        "applied": applied,
        "attrs_updated": len(actuals_acc),
    }


def _d_active_layer_set(params, scene):
    """Select ``layer_id`` as the timeline's current layer selection.

    2026.2 has no editing-active-layer API (keyframe writes always address each
    object's own layer), so the old tool is mapped onto the closest verified
    concept: the layers selection over the whole animation range. Verified stubs:
      * csc.domain.Scene.data_viewer() / csc.model.DataViewer.get_animation_size()
      * csc.domain.Session.take_layers_selector() -> csc.layers.Selector
      * csc.layers.Selector.set_full_selection_by_parts(list[csc.Guid], int, int)
    """
    layer_id_str = params.get("layer_id")
    if not layer_id_str:
        raise ValueError("'layer_id' is required")
    lid, _ = _resolve_layer(scene, layer_id_str)
    if lid is None:
        raise ValueError(f"layer_id not found: {layer_id_str!r}")

    first_frame, last_frame = _animation_range(scene)

    def mod(model, update, sc, session):
        selector = session.take_layers_selector()
        selector.set_full_selection_by_parts([lid], first_frame, last_frame)

    _checked_modify(scene, "marionette-mcp: select layer", mod, session=True)
    return {
        "layer_id": layer_id_str,
        "set": True,
        "frame_range": [first_frame, last_frame],
        "semantics": "timeline-layer-selection",
    }


def _d_bake_range(params, scene):
    """Bake keyframes across a frame range on the given layer.

    Pattern from commands/animation_scripts/reverse_animation.py — calls
    layers_editor.set_fixed_interpolation_or_key_if_need(layer_id, frame, True)
    for every frame in [frame_start, frame_end] to materialize per-frame keys.
    """
    layer_id_str = params.get("layer_id")
    frame_start = int(params.get("frame_start", 0))
    frame_end = int(params.get("frame_end", 0))
    if not layer_id_str:
        raise ValueError("'layer_id' is required")
    if frame_end < frame_start:
        raise ValueError("frame_end must be >= frame_start")
    lid, _ = _resolve_layer(scene, layer_id_str)
    if lid is None:
        raise ValueError(f"layer_id not found: {layer_id_str!r}")

    out = {
        "layer_id": layer_id_str,
        "frame_start": frame_start,
        "frame_end": frame_end,
        "baked_count": 0,
    }

    def mod(model, update, sc, session):
        # csc.layers.Editor.set_fixed_interpolation_or_key_if_need(Guid, int, bool)
        editor = model.layers_editor()
        baked = 0
        for frame in range(frame_start, frame_end + 1):
            editor.set_fixed_interpolation_or_key_if_need(lid, frame, True)
            baked += 1
        out["baked_count"] = baked

    _checked_modify(scene, "marionette-mcp: bake range", mod, session=True)
    return out


# ============================================================================
# Schema (introspection cache)
# ============================================================================


# ============================================================================
# Schema (introspection)
# ============================================================================


def _extract_module_schema(module_obj, _seen=None, _depth=0, _max_depth=4):
    """Reflect a module into a JSON-able tree of names, signatures and docs."""
    import inspect

    if _seen is None:
        _seen = set()
    if id(module_obj) in _seen or _depth > _max_depth:
        return {"_truncated": True}
    _seen.add(id(module_obj))

    schema = {}
    for name in dir(module_obj):
        if name.startswith("__"):
            continue
        try:
            attr = getattr(module_obj, name)
        except Exception as e:
            schema[name] = {"type": "unreadable", "error": str(e)}
            continue

        if inspect.ismodule(attr):
            schema[name] = _extract_module_schema(attr, _seen, _depth + 1, _max_depth)
        elif inspect.isclass(attr):
            schema[name] = {
                "type": "class",
                "methods": [m for m in dir(attr) if not m.startswith("__")],
                "doc": (getattr(attr, "__doc__", "") or "").strip(),
            }
        elif callable(attr):
            try:
                sig = str(inspect.signature(attr))
            except (ValueError, TypeError):
                sig = "(...)"
            schema[name] = {
                "type": "function",
                "signature": sig,
                "doc": (getattr(attr, "__doc__", "") or "").strip(),
            }
        else:
            schema[name] = {"type": "value", "repr": _schema_safe_repr(attr)}
    return schema


def _schema_safe_repr(obj):
    try:
        text = repr(obj)
    except Exception:
        return "<unrepresentable>"
    return text if len(text) <= 200 else text[:200] + "..."


def _d_schema_get(params, scene):
    """Return the live csc.* API surface (cached client-side by the MCP server)."""
    import csc

    payload = {
        "csc": _extract_module_schema(csc),
        "runtime_version": RUNTIME_VERSION,
    }
    schema_json = json.dumps(payload, default=str)
    return {
        "schema_json_size": len(schema_json),
        "schema_json": schema_json,
    }


# ============================================================================
# Internals
# ============================================================================


def _safe_call(fn):
    try:
        return fn()
    except Exception:
        return None


def _quat_to_euler_xyz(qx, qy, qz, qw):
    """Convert a quaternion (x,y,z,w) to XYZ Euler angles (radians).

    Standard pitch-roll-yaw from quaternion, math via stdlib only.
    Returns [rx, ry, rz].
    """
    import math as _m

    # roll (X-axis rotation)
    sinr_cosp = 2.0 * (qw * qx + qy * qz)
    cosr_cosp = 1.0 - 2.0 * (qx * qx + qy * qy)
    rx = _m.atan2(sinr_cosp, cosr_cosp)
    # pitch (Y-axis rotation)
    sinp = 2.0 * (qw * qy - qz * qx)
    if abs(sinp) >= 1.0:
        ry = _m.copysign(_m.pi / 2.0, sinp)
    else:
        ry = _m.asin(sinp)
    # yaw (Z-axis rotation)
    siny_cosp = 2.0 * (qw * qz + qx * qy)
    cosy_cosp = 1.0 - 2.0 * (qy * qy + qz * qz)
    rz = _m.atan2(siny_cosp, cosy_cosp)
    return [rx, ry, rz]


def _vec_to_list(v):
    """Coerce a csc vec-like (Vec3f, numpy array, list, tuple) into [x, y, z]."""
    if v is None:
        return None
    # Try attribute access first (csc Vec types expose .x/.y/.z)
    if all(hasattr(v, c) for c in "xyz"):
        try:
            return [float(v.x), float(v.y), float(v.z)]
        except Exception:
            pass
    # Try indexed access (lists, tuples, numpy)
    try:
        return [float(v[0]), float(v[1]), float(v[2])]
    except Exception:
        return None


_HANDLERS = {
    "echo": _d_echo,
    "exec_csc": _d_exec_csc,
    "call_action": _d_call_action,
    "scene_info": _d_scene_info,
    "selection_get": _d_selection_get,
    "selection_set": _d_selection_set,
    "selection_clear": _d_selection_clear,
    "objects_list": _d_objects_list,
    "layers_list": _d_layers_list,
    "keyframes_get": _d_keyframes_get,
    "keyframe_set": _d_keyframe_set,
    "autopose_run": _d_autopose_run,
    "autophysics_run": _d_autophysics_run,
    "telemetry_read": _d_telemetry_read,
    "fbx_import": _d_fbx_import,
    "fbx_export": _d_fbx_export,
    "frame_get": _d_frame_get,
    "frame_set": _d_frame_set,
    "schema_get": _d_schema_get,
    # New in v0.2 — scene file I/O
    "save_scene": _d_save_scene,
    "load_scene": _d_load_scene,
    "new_scene": _d_new_scene,
    # New in v0.2 — hierarchy + transforms
    "object_hierarchy": _d_object_hierarchy,
    "object_transform_get": _d_object_transform_get,
    "motion_sample": _d_motion_sample,
    "object_attributes_list": _d_object_attributes_list,
    # New in v0.2 — layer ops
    "layer_visible_set": _d_layer_visible_set,
    "layer_locked_set": _d_layer_locked_set,
    # New in v0.2 — object edit
    "object_delete": _d_object_delete,
    "object_duplicate": _d_object_duplicate,
    "object_duplicate_finish": _d_object_duplicate_finish,
    # New in v0.2 — viewport
    "viewport_screenshot": _d_viewport_screenshot,
    # New in v0.3 — layer create/delete + undo/redo + range bake
    "layer_add": _d_layer_add,
    "layer_delete": _d_layer_delete,
    "undo": _d_undo,
    "redo": _d_redo,
    "bake_range": _d_bake_range,
    "selection_filter": _d_selection_filter,
    "active_layer_get": _d_active_layer_get,
    "active_layer_set": _d_active_layer_set,
    # v0.4 — proper keyframe add/remove + scale
    "keyframe_add": _d_keyframe_add,
    "keyframe_remove": _d_keyframe_remove,
    "controller_scale_set": _d_set_controller_scale,
    # v0.5
    "selection_extend": _d_selection_extend,
    "selection_subtract": _d_selection_subtract,
    "telemetry_read_range": _d_telemetry_read_range,
}


# ---------------------------------------------------------------------------
# Liveness
# ---------------------------------------------------------------------------


def _cascadeur_version():
    """The running Cascadeur's version, e.g. ``2026.3.0`` (stub: csc.SystemVariables)."""
    try:
        import csc

        return str(csc.SystemVariables.git_version())
    except Exception:
        return None


def _d_ping(params, scene):
    """Cheap identity/liveness probe: proves the runtime is loaded and on-thread."""
    return {
        "pong": True,
        "runtime_version": RUNTIME_VERSION,
        "python": sys.version.split()[0],
        "cascadeur_version": _cascadeur_version(),
        "executable": sys.executable,
        "has_scene": scene is not None,
    }


_HANDLERS["ping"] = _d_ping


# ===========================================================================
# Animation pipeline handlers (1.2): rig dump and audit, pose keys, fulcrum
# spans, GLB obstacles, viewport camera and mode. Each was first proven as a
# loose script while blocking Ada's dash vault on the UE5 Quinn rig.
# ===========================================================================


def _objects_by_name(scene):
    mv = scene.model_viewer()
    out = {}
    for oid in mv.get_objects():
        try:
            out[mv.get_object_name(oid)] = oid
        except Exception:
            continue
    return out


def _global_position(scene, oid, frame):
    import numpy as np

    mv = scene.model_viewer()
    bv = mv.behaviour_viewer()
    dv = mv.data_viewer()
    t = bv.get_behaviour_by_name(oid, "Transform")
    gid = bv.get_behaviour_data(t, "global_position")
    return [float(x) for x in np.asarray(dv.get_data_value(gid, frame))]


def _d_rig_rest_dump(params, scene):
    """World positions of every point controller, limb direction and joint at a frame."""
    frame = int(params.get("frame", 0))
    types = params.get("types") or ["Point", "Limb Direction", "Joint"]
    mv = scene.model_viewer()
    points, errors = {}, {}
    for name, oid in _objects_by_name(scene).items():
        try:
            ty = mv.get_object_type_name(oid)
        except Exception:
            continue
        if ty not in types:
            continue
        try:
            points[name] = [ty] + _global_position(scene, oid, frame)
        except Exception as exc:
            errors[name] = f"{type(exc).__name__}: {exc}"
    return {"frame": frame, "count": len(points), "points": points, "errors": errors}


def _d_rig_audit(params, scene):
    """Inventory a rig: object types, joints against an expected list, contact-point behaviours."""
    mv = scene.model_viewer()
    bv = mv.behaviour_viewer()
    expected = params.get("expected_joints") or []
    contact_points = params.get("contact_points") or []
    objs = _objects_by_name(scene)
    by_type = {}
    names_by_type = {}
    for name, oid in objs.items():
        try:
            ty = mv.get_object_type_name(oid)
        except Exception:
            ty = "<unknown>"
        by_type[ty] = by_type.get(ty, 0) + 1
        names_by_type.setdefault(ty, []).append(name)
    joints = set(names_by_type.get("Joint", []))
    behaviours = {}
    for name in contact_points:
        oid = objs.get(name)
        if oid is None:
            behaviours[name] = None
            continue
        found = {}
        for bname in ("FulcrumPoint", "Transform"):
            try:
                found[bname] = bv.get_behaviour_by_name(oid, bname) is not None
            except Exception:
                found[bname] = False
        behaviours[name] = found
    return {
        "object_count": sum(by_type.values()),
        "types": by_type,
        "joint_count": len(joints),
        "missing_joints": sorted(set(expected) - joints),
        "extra_joints": sorted(joints - set(expected)) if expected else [],
        "names_by_type": {k: sorted(v)[:400] for k, v in names_by_type.items() if k != "Joint"},
        "contact_point_behaviours": behaviours,
    }


def _d_pose_keys_set(params, scene):
    """Key world positions for controller points. ``keys`` is {frame: {name: [x, y, z]}}."""
    import csc
    import numpy as np

    keys = params.get("keys") or {}
    if not isinstance(keys, dict) or not keys:
        raise ValueError("keys must be a non-empty {frame: {object_name: [x, y, z]}} mapping")
    frames_total = params.get("frames")
    reset = bool(params.get("reset", False))
    interp_name = params.get("interpolation")
    interp = _interpolation_enum(interp_name) if interp_name else None
    objs = _objects_by_name(scene)
    missing = sorted({n for fk in keys.values() for n in fk if n not in objs})
    if missing:
        raise ValueError("unknown objects: " + ", ".join(missing[:20]))
    if reset and not frames_total:
        raise ValueError("reset needs frames (the clip length)")
    written = {"frames": 0, "values": 0}
    at = {}

    # A key past the end of the clip: grow the clip first. Writing a value there fails
    # ("cannot set value on frame 5 ... last frame in animation is 0", found live
    # 2026-12-02 on the 1-frame Cascy sample), and the layer edit that grows it must
    # not share a modify_update with value writes (see _d_keyframe_set).
    last_key = max(int(f) for f in keys)
    # reset: the clip becomes ``length`` frames, 0..length-1, and never shorter than the
    # last key. Found live 2026-12-02: reset_frames=48 with a key on frame 48 failed in
    # run_update ("flat_map::at key not found"), and reset_frames=49 left a 50-frame clip
    # with an unkeyed frame 49 that then had to be removed layer by layer. Keying needs one
    # spare frame after the last key inside the same edit, so the spare frame is added
    # here and trimmed in a second edit below.
    length = max(int(frames_total), last_key + 1) if reset else None
    if not reset and last_key > _animation_range(scene)[1]:

        def extend(model, update, sc, session):
            le = model.layers_editor()
            for lid in list(scene.layers_viewer().all_layer_ids()):
                if not lid.is_null():
                    le.set_fixed_interpolation_or_key_if_need(lid, last_key, True)

        _checked_modify(scene, "marionette-mcp: extend clip for pose keys", extend, session=True)
        written["extended_to_frame"] = last_key

    def mod(model, update, updater):
        lv = scene.layers_viewer()
        le = model.layers_editor()
        if reset:
            # Remove every existing key except frame 0 first. Setting the clip length
            # alone leaves old keys pinning their old poses (found live 2026-11-11:
            # a retimed take still held its pre-retime apex key).
            for lid in lv.all_layer_ids():
                if lid.is_null():
                    continue
                for f in list(lv.layer(lid).key_frame_indices()):
                    if int(f) != 0:
                        le.unset_section(int(f), lid)
            empty = csc.layers.layer.Section()
            for lid in lv.all_layer_ids():
                if not lid.is_null():
                    le.set_section(empty, length, lid)
            model.fit_animation_size_by_layers()
            updater.generate_update()
        layer_ids = [lid for lid in lv.all_layer_ids() if not lid.is_null()]
        for fs in sorted(keys, key=int):
            f = int(fs)
            ids = set()
            for name, p in keys[fs].items():
                at.update(step=f"keying {name!r} at frame {f}")
                node = update.get_object_by_id(objs[name]).root_group().node_deep("Position")
                if node is None:
                    raise ValueError(f"{name!r} has no Position channel; key a point controller")
                node.set_value(np.asarray(p, dtype=float), f)
                ids.add(node.data_id())
                written["values"] += 1
            at.update(step=f"setting a key on every layer at frame {f}")
            for lid in layer_ids:
                le.set_fixed_interpolation_or_key_if_need(lid, f, True)
            at.update(step=f"fixing interpolation at frame {f}")
            model.set_fixed_interpolation_if_need(ids, f)
            at.update(step=f"updating the rig at frame {f}")
            updater.run_update(ids, f)
            written["frames"] += 1
        if interp is not None:
            at.update(step=f"setting {str(interp_name).upper()} interpolation")
            _apply_interpolation(scene, le, [int(f) for f in keys], interp)
            written["interpolation"] = str(interp_name).upper()
        at.update(step="normalising sections")
        le.normalize_sections(scene)

    try:
        _checked_modify(scene, params.get("title") or "marionette-mcp pose keys", mod, update=True)
    except RuntimeError as exc:
        where = f" while {at['step']}" if at else ""
        raise RuntimeError(f"{exc}{where}. Nothing was keyed; the scene is unchanged.") from exc
    if reset:

        def trim(model, update, sc, session):
            le = model.layers_editor()
            for lid in list(scene.layers_viewer().all_layer_ids()):
                if lid.is_null():
                    continue
                if length - 1 > last_key:
                    le.set_fixed_interpolation_or_key_if_need(lid, length - 1, True)
                le.unset_section(length, lid)

        try:
            _checked_modify(scene, "marionette-mcp: trim clip after pose keys", trim, session=True)
        except RuntimeError as exc:
            written["trim_failed"] = str(exc)
        written["clip_frames"] = _animation_range(scene)[1] + 1
        written["last_frame"] = length - 1
    return written


def _interpolation_enum(name):
    import csc

    enum = csc.layers.layer.Interpolation
    key = str(name).upper()
    if not hasattr(enum, key):
        options = [m for m in dir(enum) if not m.startswith("_")]
        raise ValueError(f"unknown interpolation {name!r}; options: {options}")
    return getattr(enum, key)


def _apply_interpolation(scene, le, frames, interp):
    lv = scene.layers_viewer()
    layer_ids = [lid for lid in lv.all_layer_ids() if not lid.is_null()]

    def setsec(sec):
        sec.interval.interpolation = interp

    skipped = []
    for f in frames:
        for lid in layer_ids:
            # A layer without a key at f has no section to change there (fingers layers often
            # carry fewer keys); change_section would raise "invalid map<K, T> key".
            if int(f) not in {int(k) for k in lv.layer(lid).key_frame_indices()}:
                skipped.append([int(f), _id_str(lid)])
                continue
            le.change_section(int(f), lid, setsec)
    return skipped


def _d_interpolation_set(params, scene):
    """Set the interpolation of the sections starting at the given key frames, on every layer."""
    frames = params.get("frames") or []
    if not frames:
        raise ValueError("frames must list the key frames whose following section to change")
    interp = _interpolation_enum(params.get("interpolation", "BEZIER"))

    skipped = []

    def mod(model, update, updater):
        le = model.layers_editor()
        skipped.extend(_apply_interpolation(scene, le, frames, interp) or [])
        le.normalize_sections(scene)

    _checked_modify(scene, "marionette-mcp interpolation", mod, update=True)
    return {
        "frames": [int(f) for f in frames],
        "interpolation": str(params.get("interpolation", "BEZIER")).upper(),
        "skipped_no_key": len(skipped),
    }


def _frames_to_spans(frames):
    spans = []
    for f in frames:
        if spans and f == spans[-1][1] + 1:
            spans[-1][1] = f
        else:
            spans.append([f, f])
    return spans


def _d_fulcrum_spans_set(params, scene):
    """Turn fulcrum points on for frame spans and off elsewhere. spans: {name: [[a, b], ...]}."""
    spans = params.get("spans") or {}
    on_value = int(params.get("on_value", 1))
    objs = _objects_by_name(scene)
    missing = [n for n in spans if n not in objs]
    if missing:
        raise ValueError("unknown objects: " + ", ".join(missing))
    mv = scene.model_viewer()
    bv = mv.behaviour_viewer()
    dv = mv.data_viewer()
    n = int(dv.get_animation_size())
    no_behaviour = []

    def mod(model, update, updater):
        de = model.data_editor()
        for name, ranges in spans.items():
            b = bv.get_behaviour_by_name(objs[name], "FulcrumPoint")
            if b is None:
                no_behaviour.append(name)
                continue
            did = bv.get_behaviour_data(b, "fulcrum_state")
            for f in range(n):
                on = any(int(a) <= f <= int(z) for a, z in ranges)
                de.set_data_value(did, f, on_value if on else 0)

    _checked_modify(scene, "marionette-mcp fulcrum spans", mod, update=True)
    readback = {}
    for name in spans:
        if name in no_behaviour:
            continue
        b = bv.get_behaviour_by_name(objs[name], "FulcrumPoint")
        did = bv.get_behaviour_data(b, "fulcrum_state")
        on = [f for f in range(n) if int(dv.get_data_value(did, f))]
        readback[name] = _frames_to_spans(on)
    return {"frames": n, "readback": readback, "no_fulcrum_behaviour": no_behaviour}


def _d_glb_import(params, scene):
    """Import a .glb/.gltf (an obstacle or prop) into the scene; returns the new object names."""
    import csc

    path = params.get("path")
    if not isinstance(path, str) or not os.path.exists(path):
        raise ValueError(f"file not found: {path!r}")
    before = set(_objects_by_name(scene))
    options = csc.glb.ImportOptions()
    options.throw_exception = True
    options.scale_factor = float(params.get("scale_factor", 100.0))
    csc.glb.process_import(scene, path.replace("\\", "/"), options)
    mv = scene.model_viewer()
    new = []
    for name, oid in _objects_by_name(scene).items():
        if name not in before:
            try:
                new.append({"name": name, "type": mv.get_object_type_name(oid)})
            except Exception:
                new.append({"name": name, "type": None})
    return {"imported": new}


def _d_viewport_set(params, scene):
    """Set the active viewport's camera (position, target), visualiser mode and frame."""
    import csc
    import numpy as np

    app = csc.app.get_application()
    view_scene = app.current_scene()
    dvp = view_scene.active_viewport().domain_viewport()
    result = {}
    mode = params.get("mode")
    if mode:
        enum = getattr(csc.view, "ViewportMode", None)
        if enum is None or not hasattr(enum, mode):
            options = [m for m in dir(enum) if not m.startswith("_")] if enum else []
            raise ValueError(f"unknown viewport mode {mode!r}; options: {options}")
        dvp.set_mode_visualizers(getattr(enum, mode))
        result["mode"] = mode
    cam = params.get("camera")
    if cam:
        cs = dvp.camera_struct()
        cs.position = np.asarray(cam["position"], dtype=float)
        cs.target = np.asarray(cam["target"], dtype=float)
        dvp.set_camera_struct(cs)
        cs = dvp.camera_struct()
        result["camera"] = {
            "position": [float(x) for x in np.asarray(cs.position)],
            "target": [float(x) for x in np.asarray(cs.target)],
        }
    if params.get("frame") is not None:
        scene.set_current_frame(int(params["frame"]))
        result["frame"] = int(params["frame"])
    return result


def _d_scene_timing(params, scene):
    """Clip length and gravity per frame (cm/frame^2) of the open scene."""
    import csc

    out = {"frames": int(scene.data_viewer().get_animation_size())}
    try:
        view = csc.app.get_application().current_scene()
        if params.get("scene_name"):
            view = _view_scene_by_name(params["scene_name"])
        out["gravity_per_frame"] = float(view.gravity_per_frame())
    except Exception as exc:
        out["gravity_error"] = f"{type(exc).__name__}: {exc}"
    return out


_HANDLERS.update(
    {
        "rig_rest_dump": _d_rig_rest_dump,
        "rig_audit": _d_rig_audit,
        "pose_keys_set": _d_pose_keys_set,
        "fulcrum_spans_set": _d_fulcrum_spans_set,
        "glb_import": _d_glb_import,
        "viewport_set": _d_viewport_set,
        "interpolation_set": _d_interpolation_set,
        "scene_timing": _d_scene_timing,
    }
)


def _section_interpolation(layer, frame):
    for getter in ("actual_section", "section"):
        fn = getattr(layer, getter, None)
        if fn is None:
            continue
        try:
            sec = fn(frame)
            return str(sec.interval.interpolation).split(".")[-1]
        except Exception:
            continue
    return None


def _d_keys_report(params, scene):
    """Every layer's key frames and the interpolation of the section after each key."""
    lv = scene.layers_viewer()
    layers = []
    union = set()
    for lid in lv.all_layer_ids():
        if lid.is_null():
            continue
        layer = lv.layer(lid)
        try:
            name = str(layer.header.name)
        except Exception:
            name = _id_str(lid)
        frames = [int(f) for f in layer.key_frame_indices()]
        union.update(frames)
        layers.append(
            {
                "id": _id_str(lid),
                "name": name,
                "key_frames": frames,
                "interpolation": {str(f): _section_interpolation(layer, f) for f in frames},
            }
        )
    return {
        "frames_count": int(scene.data_viewer().get_animation_size()),
        "key_frames": sorted(union),
        "layers": layers,
    }


def _d_fulcrum_spans_get(params, scene):
    """Frame spans where each named point's fulcrum is on."""
    objs = _objects_by_name(scene)
    mv = scene.model_viewer()
    bv = mv.behaviour_viewer()
    dv = mv.data_viewer()
    n = int(dv.get_animation_size())
    out = {}
    for name in params.get("points") or []:
        oid = objs.get(name)
        if oid is None:
            out[name] = None
            continue
        b = bv.get_behaviour_by_name(oid, "FulcrumPoint")
        if b is None:
            out[name] = None
            continue
        did = bv.get_behaviour_data(b, "fulcrum_state")
        out[name] = _frames_to_spans([f for f in range(n) if int(dv.get_data_value(did, f))])
    return {"frames": n, "spans": out}


_HANDLERS.update({"keys_report": _d_keys_report, "fulcrum_spans_get": _d_fulcrum_spans_get})


def _d_keys_add(params, scene):
    """Add a key on every layer at each frame, keeping the current pose there."""
    frames = sorted({int(f) for f in params.get("frames") or []})
    n = int(scene.data_viewer().get_animation_size())
    frames = [f for f in frames if 0 <= f < n]

    def mod(model, update, updater):
        lv = scene.layers_viewer()
        le = model.layers_editor()
        for lid in lv.all_layer_ids():
            if lid.is_null():
                continue
            for f in frames:
                le.set_fixed_interpolation_or_key_if_need(lid, f, True)
        le.normalize_sections(scene)

    if frames:
        _checked_modify(scene, "marionette-mcp add keys", mod, update=True)
    return {"keyed_frames": frames}


_HANDLERS["keys_add"] = _d_keys_add


def _quick_windows(title=None):
    import shiboken6
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQuick import QQuickWindow

    out = []
    for w in QGuiApplication.instance().allWindows():
        if not w.isVisible() or (title is not None and w.title() != title):
            continue
        try:
            out.append(
                (w.title(), shiboken6.wrapInstance(shiboken6.getCppPointer(w)[0], QQuickWindow))
            )
        except Exception:
            continue
    return out


def _quick_buttons(item, found):
    cn = item.metaObject().className()
    if "Button" in cn and item.property("text"):
        found.append(item)
    for child in item.childItems():
        _quick_buttons(child, found)
    return found


def _d_dialogs_list(params, scene):
    """Visible Cascadeur dialogs (non-main windows) and their button labels."""
    out = []
    for title, qw in _quick_windows():
        if title.endswith("- Cascadeur") or not title:
            continue
        labels = [b.property("text") for b in _quick_buttons(qw.contentItem(), [])]
        text, buttons = _dialog_text_and_buttons(title, [], labels)
        out.append({"title": title, "buttons": buttons, "text": text})
    return {"dialogs": out}


def _d_dialog_answer(params, scene):
    """Press the button labelled ``button`` in every visible dialog titled ``title``."""
    from PySide6.QtCore import QMetaObject

    title, label = params.get("title"), params.get("button")
    pressed = 0
    for _, qw in _quick_windows(title):
        for b in _quick_buttons(qw.contentItem(), []):
            if b.property("text") == label:
                QMetaObject.invokeMethod(b, "clicked")
                pressed += 1
                break
    return {"title": title, "button": label, "pressed": pressed}


_HANDLERS.update({"dialogs_list": _d_dialogs_list, "dialog_answer": _d_dialog_answer})


# ===========================================================================
# Behaviours (1.3): every physics/IK property on any object, and local rotation
# keys for box controllers such as fingers. Hands, feet and fingers carry
# FulcrumPoint, Fixation, FulcrumGroup, AutoPhysicsApply, SecondaryMotion,
# CompensationMotion, Ragdoll, CollisionPenetrationCleaning, SeparationOfMotion
# and AngleConstraints; the Center of mass carries per-frame AutoPhysics weights.
# ===========================================================================

PHYSICS_BEHAVIOURS = (
    "FulcrumPoint",
    "Fixation",
    "ToolFixation",
    "FulcrumGroup",
    "AutoPhysicsApply",
    "SecondaryMotion",
    "CompensationMotion",
    "Ragdoll",
    "CollisionPenetrationCleaning",
    "SeparationOfMotion",
    "AngleConstraints",
    "AutoPhysics",
    "CenterOfMass",
)


def _plain(value):
    import numpy as np

    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if hasattr(value, "to_euler_angles_x_y_z"):
        try:
            return {
                "euler_xyz_deg": [
                    round(float(a), 4)
                    for a in np.degrees(np.asarray(value.to_euler_angles_x_y_z()))
                ]
            }
        except Exception:
            pass
    try:
        arr = np.asarray(value, dtype=float)
        return [round(float(x), 5) for x in arr.ravel()] if arr.ndim else float(arr)
    except Exception:
        return str(value)[:80]


def _prop_id(bv, b, prop):
    for kind, getter in (("setting", bv.get_behaviour_setting), ("data", bv.get_behaviour_data)):
        try:
            return kind, getter(b, prop)
        except Exception:
            continue
    return None, None


def _d_behaviours_get(params, scene):
    """Properties and values of named behaviours on named objects at ``frame``."""
    names = params.get("object_names") or []
    wanted = params.get("behaviours") or list(PHYSICS_BEHAVIOURS)
    frame = int(params.get("frame", 0))
    objs = _objects_by_name(scene)
    mv = scene.model_viewer()
    bv = mv.behaviour_viewer()
    dv = mv.data_viewer()
    out = {}
    for name in names:
        oid = objs.get(name)
        if oid is None:
            out[name] = None
            continue
        entry = {}
        for b in bv.get_behaviours(oid):
            bname = bv.get_behaviour_name(b)
            if bname not in wanted:
                continue
            props = {}
            for prop in bv.get_behaviour_property_names(b):
                kind, pid = _prop_id(bv, b, prop)
                if kind is None:
                    continue
                try:
                    raw = (
                        dv.get_setting_value(pid)
                        if kind == "setting"
                        else dv.get_data_value(pid, frame)
                    )
                except Exception:
                    continue
                props[prop] = {"kind": kind, "value": _plain(raw)}
            entry[bname] = props
        out[name] = entry
    return {"frame": frame, "objects": out}


def _native(value, current):
    import numpy as np

    if isinstance(current, bool) or isinstance(value, bool):
        return bool(value)
    if isinstance(current, int) and not isinstance(current, bool):
        return int(value)
    if isinstance(value, (list, tuple)):
        return np.asarray(value, dtype=float)
    return float(value)


def _d_behaviour_set(params, scene):
    """Set one behaviour property on objects. Data properties take ``frames`` (default all)."""
    names = params.get("object_names") or []
    bname = params.get("behaviour")
    prop = params.get("property")
    value = params.get("value")
    frames = params.get("frames")
    objs = _objects_by_name(scene)
    missing = [n for n in names if n not in objs]
    if missing:
        raise ValueError("unknown objects: " + ", ".join(missing))
    mv = scene.model_viewer()
    bv = mv.behaviour_viewer()
    dv = mv.data_viewer()
    n = int(dv.get_animation_size())
    targets = []
    for name in names:
        b = bv.get_behaviour_by_name(objs[name], bname)
        if b is None:
            raise ValueError(f"{name!r} has no {bname!r} behaviour")
        kind, pid = _prop_id(bv, b, prop)
        if kind is None:
            raise ValueError(f"{bname}.{prop} is not a data or setting property on {name!r}")
        targets.append((name, kind, pid))
    written = {}

    def mod(model, update, updater):
        de = model.data_editor()
        for name, kind, pid in targets:
            if kind == "setting":
                current = dv.get_setting_value(pid)
                de.set_setting_value(pid, _native(value, current))
                written[name] = "setting"
            else:
                fs = range(n) if frames is None else [int(f) for f in frames if 0 <= int(f) < n]
                current = dv.get_data_value(pid, 0)
                v = _native(value, current)
                count = 0
                for f in fs:
                    de.set_data_value(pid, f, v)
                    count += 1
                written[name] = f"data on {count} frames"

    _checked_modify(scene, f"marionette-mcp set {bname}.{prop}", mod, update=True)
    readback = {}
    for name, kind, pid in targets:
        f0 = 0 if frames is None or not frames else int(frames[0])
        readback[name] = _plain(
            dv.get_setting_value(pid) if kind == "setting" else dv.get_data_value(pid, f0)
        )
    return {"written": written, "readback": readback}


def _d_local_rotation_keys_set(params, scene):
    """Key local rotations: keys = {frame: {object: [rx, ry, rz] degrees}} applied on top of
    the object's local rotation at ``base_frame`` (its rest pose on a fresh rig)."""
    import math

    import csc

    keys = params.get("keys") or {}
    base_frame = int(params.get("base_frame", 0))
    objs = _objects_by_name(scene)
    missing = sorted({nm for fk in keys.values() for nm in fk if nm not in objs})
    if missing:
        raise ValueError("unknown objects: " + ", ".join(missing[:20]))
    written = {"frames": 0, "values": 0}

    def mod(model, update, updater):
        lv = scene.layers_viewer()
        le = model.layers_editor()
        layer_ids = [lid for lid in lv.all_layer_ids() if not lid.is_null()]
        base = {}
        for nm, q in (params.get("base_quaternions") or {}).items():
            w, x, y, z = (float(v) for v in q)
            base[nm] = csc.math.Rotation.from_quaternion(w, x, y, z)
        for fk in keys.values():
            for nm in fk:
                if nm not in base:
                    node = (
                        update.get_object_by_id(objs[nm]).root_group().node_deep("Local Rotation")
                    )
                    base[nm] = node.value(base_frame)
        for fs in sorted(keys, key=int):
            f = int(fs)
            ids = set()
            for nm, deg in keys[fs].items():
                node = update.get_object_by_id(objs[nm]).root_group().node_deep("Local Rotation")
                rx, ry, rz = (math.radians(float(a)) for a in (list(deg) + [0, 0, 0])[:3])
                delta = csc.math.Rotation.from_euler(rx, ry, rz)
                node.set_value(base[nm] * delta if hasattr(base[nm], "__mul__") else delta, f)
                ids.add(node.data_id())
                written["values"] += 1
            for lid in layer_ids:
                le.set_fixed_interpolation_or_key_if_need(lid, f, True)
            model.set_fixed_interpolation_if_need(ids, f)
            updater.run_update(ids, f)
            written["frames"] += 1
        le.normalize_sections(scene)

    _checked_modify(scene, "marionette-mcp local rotation keys", mod, update=True)
    return written


_HANDLERS.update(
    {
        "behaviours_get": _d_behaviours_get,
        "behaviour_set": _d_behaviour_set,
        "local_rotation_keys_set": _d_local_rotation_keys_set,
    }
)


# ===========================================================================
# Settings panels (1.3): Cascadeur's Physics settings (AutoPhysics modes,
# corrector, smoothing, compensation, separation, secondary motion, ballistics,
# friction, jerk weights) and Scene settings (FPS, Fulcrum Motion Cleaning,
# Inbetweening, Mirror, Motion Generation, ...) are QML panels with no Python
# API. Each open scene tab owns one copy of each panel.
# ===========================================================================


def _main_quick_window():
    for title, qw in _quick_windows():
        if title.endswith("- Cascadeur"):
            return qw
    raise RuntimeError("Cascadeur main window not found")


def _qml_base(item):
    try:
        return item.metaObject().className().split("_QML")[0]
    except RuntimeError:  # item deleted by a Loader while walking
        return ""


def _walk_items(item, acc, pred):
    try:
        if pred(item):
            acc.append(item)
        children = list(item.childItems())
    except RuntimeError:
        return acc
    for child in children:
        _walk_items(child, acc, pred)
    return acc


def _settings_panels():
    window = _main_quick_window()  # keep the wrapper alive while walking its items
    root = window.contentItem()
    panels = _walk_items(root, [], lambda it: _qml_base(it) == "ViewSettings")
    out = []
    for p in panels:
        m = p.property("model")
        groups = [str(m.data(m.index(r, 0), 259)) for r in range(m.rowCount())]
        out.append((p, groups))
    return out


def _panel_kind(groups):
    if "AutoPhysics" in groups or "Physics corrector" in groups:
        return "physics"
    if "FPS" in groups or "Fulcrum Motion Cleaning" in groups:
        return "scene"
    return "other"


def _panel_rows(panel):
    """(group, label, control_kind, value, flow_item) for every labelled row."""
    rows = []
    for delegate in _walk_items(panel, [], lambda it: _qml_base(it) == "ViewSettingsGroupDelegate"):
        group = None
        for t in _walk_items(delegate, [], lambda it: _qml_base(it) == "Text"):
            group = t.property("text")
            break
        for container in _walk_items(
            delegate, [], lambda it: _qml_base(it) == "ViewSettingsGroupContainer"
        ):
            for row in container.childItems():
                texts = [c for c in row.childItems() if _qml_base(c) == "Text"]
                flows = [c for c in row.childItems() if "Flow" in c.metaObject().className()]
                if not texts or not flows:
                    continue
                label = texts[0].property("text")
                flow = flows[0]
                kind, value = "unknown", None
                bools = _walk_items(flow, [], lambda it: _qml_base(it) == "BoolSwitcher")
                sliders = _walk_items(
                    flow,
                    [],
                    lambda it: _qml_base(it) == "Slider" and it.property("value") is not None,
                )
                enums = _walk_items(flow, [], lambda it: _qml_base(it) == "EnumButtonsGroup")
                checks = _walk_items(flow, [], lambda it: _qml_base(it) == "CheckBox")
                numbers = _walk_items(flow, [], lambda it: _qml_base(it) == "NumberInput")
                if bools:
                    kind, value = "bool", bool(bools[0].property("boolUnitValue"))
                elif sliders:
                    kind, value = "number", float(sliders[0].property("value"))
                elif enums:
                    buttons = _walk_items(flow, [], lambda it: _qml_base(it) == "CheckButton")
                    options = [_button_text(b) for b in buttons]
                    current = [_button_text(b) for b in buttons if b.property("checked")]
                    kind, value = (
                        "enum",
                        {"current": current[0] if current else None, "options": options},
                    )
                elif checks:
                    kind, value = "check", bool(checks[0].property("checked"))
                elif len(numbers) == 1:
                    kind, value = "number_input", numbers[0].property("value")
                elif numbers:
                    kind, value = "vector_input", [n.property("value") for n in numbers]
                rows.append((group, label, kind, value, flow))
    return rows


def _button_text(button):
    for t in _walk_items(button, [], lambda it: _qml_base(it) == "Text"):
        if t.property("text"):
            return t.property("text")
    return button.property("text")


def _panel_for(kind, scene_name=None):
    """All copies of a settings panel, and the copy that belongs to ``scene_name``.

    Each open scene tab owns one copy, in tab order (verified 2026-11-11: changing
    Gravity on copy 1 changed only the second tab's gravity_per_frame).
    """
    import csc

    app = csc.app.get_application()
    panels = [(p, g) for p, g in _settings_panels() if _panel_kind(g) == kind]
    tabs = [v.name() for v in app.get_scene_manager().scenes()]
    if not panels:
        raise RuntimeError(f"no {kind} settings panel found")
    # same resolution as every other handler: exact name, else a unique prefix
    target = _view_scene_by_name(scene_name).name() if scene_name else app.current_scene().name()
    index = tabs.index(target) if tabs.count(target) == 1 else None
    mine = panels[index][0] if index is not None and len(panels) == len(tabs) else None
    return panels, len(tabs), mine


def _d_settings_panel_get(params, scene):
    kind = params.get("panel", "physics")
    panels, tabs, mine = _panel_for(kind, params.get("scene_name"))
    if mine is None:
        raise RuntimeError(
            f"{len(panels)} {kind} panels for {tabs} tabs; cannot tell which is this scene's"
        )
    rows = _panel_rows(mine)
    return {
        "panel": kind,
        "copies": len(panels),
        "open_tabs": tabs,
        "rows": [{"group": g, "label": lab, "kind": k, "value": v} for g, lab, k, v, _ in rows],
    }


def _press(button):
    """Press a QML AbstractButton the way a click does: toggle it on, then emit toggled/clicked."""
    from PySide6.QtCore import QMetaObject

    if button.property("checkable") and not button.property("checked"):
        QMetaObject.invokeMethod(button, "toggle")
        QMetaObject.invokeMethod(button, "toggled")
    QMetaObject.invokeMethod(button, "clicked")


def _d_settings_panel_set(params, scene):
    """Set one row of a settings panel; refuses when more than one scene tab is open."""
    from PySide6.QtCore import Q_ARG, QMetaObject

    kind = params.get("panel", "physics")
    label = params.get("label")
    group = params.get("group")
    value = params.get("value")
    panels, tabs, mine = _panel_for(kind, params.get("scene_name"))
    if mine is None:
        raise RuntimeError(
            f"{len(panels)} copies of the {kind} settings panel for {tabs} scene tabs; "
            "cannot tell which belongs to this scene, so nothing was changed."
        )
    matches = [r for r in _panel_rows(mine) if r[1] == label and (group is None or r[0] == group)]
    if len(matches) != 1:
        raise ValueError(f"{len(matches)} rows match label={label!r} group={group!r}")
    g, row_label, k, before, flow = matches[0]
    if k == "bool":
        want = "On" if bool(value) else "Off"
        targets = [
            b
            for b in _walk_items(flow, [], lambda it: _qml_base(it) == "CheckButton")
            if _button_text(b) == want
        ]
        if not targets:
            raise RuntimeError(f"no {want!r} button in row {label!r}")
        _press(targets[0])
    elif k == "number":
        slider = _walk_items(
            flow, [], lambda it: _qml_base(it) == "Slider" and it.property("value") is not None
        )[0]
        QMetaObject.invokeMethod(slider, "setValue", Q_ARG("QVariant", float(value)))
    elif k == "enum":
        targets = [
            b
            for b in _walk_items(flow, [], lambda it: _qml_base(it) == "CheckButton")
            if _button_text(b) == str(value)
        ]
        if not targets:
            raise ValueError(f"option {value!r} not in row {label!r}")
        _press(targets[0])
    elif k == "number_input":
        box = _walk_items(flow, [], lambda it: _qml_base(it) == "NumberInput")[0]
        QMetaObject.invokeMethod(box, "numberEditingFinished", Q_ARG("QVariant", float(value)))
    elif k == "check":
        box = _walk_items(flow, [], lambda it: _qml_base(it) == "CheckBox")[0]
        if bool(box.property("checked")) != bool(value):
            QMetaObject.invokeMethod(box, "toggle")
            QMetaObject.invokeMethod(box, "toggled")
            QMetaObject.invokeMethod(box, "clicked")
    else:
        raise ValueError(f"row {label!r} has an unsupported control")
    after = [r for r in _panel_rows(mine) if r[1] == label and (group is None or r[0] == group)][0][
        3
    ]
    return {"group": g, "label": row_label, "kind": k, "before": before, "after": after}


_HANDLERS.update(
    {"settings_panel_get": _d_settings_panel_get, "settings_panel_set": _d_settings_panel_set}
)


def _d_timeline_select(params, scene):
    """Select the frame interval [first, last] on every animation layer (the timeline selection
    that interval tools such as Fulcrum Motion Cleaning and interval AutoPhysics act on)."""
    first, last = int(params["first"]), int(params["last"])
    if last - first < 0:
        raise ValueError("last must be >= first")
    lv = scene.layers_viewer()
    ids = [lid for lid in lv.all_layer_ids() if not lid.is_null()]
    selector = scene.get_layers_selector()
    selector.set_full_selection_by_parts(ids, first, last)
    sel = selector.selection()
    try:
        interval = sel.frames_interval()
        got = (
            [int(interval.first), int(interval.last)]
            if hasattr(interval, "first")
            else str(interval)
        )
    except Exception as exc:
        got = f"unreadable: {exc}"
    return {"requested": [first, last], "layers": len(ids), "selection": got}


_HANDLERS["timeline_select"] = _d_timeline_select


def _d_local_rotations_get(params, scene):
    """Local rotations of named objects at ``frame`` as [w, x, y, z] quaternions."""
    names = params.get("object_names") or []
    frame = int(params.get("frame", 0))
    objs = _objects_by_name(scene)
    out = {}
    failures = []

    def read(model, update, updater):
        try:
            for nm in names:
                node = update.get_object_by_id(objs[nm]).root_group().node_deep("Local Rotation")
                q = node.value(frame).to_quaternion()
                vals = [
                    getattr(q, c)() if callable(getattr(q, c)) else getattr(q, c) for c in "wxyz"
                ]
                out[nm] = [round(float(v), 7) for v in vals]
        except Exception as exc:
            failures.append(exc)

    _checked_modify(scene, "marionette-mcp: read local rotations", read, update=True)
    if failures:
        raise failures[0]
    return {"frame": frame, "quaternions": out}


_HANDLERS["local_rotations_get"] = _d_local_rotations_get


# ============================================================================
# AutoPosing drag: synthetic mouse events inside Cascadeur's own window
# ============================================================================
#
# AutoPosing's controllers cannot be moved through the Python API (checked live on
# 2026.2.3: they can be found and selected, nothing moves them). What does work is what a
# person does: press on the controller in the viewport and drag. These handlers build that
# drag from Qt mouse events delivered to Cascadeur's own main window, from inside the
# process. The operating system's cursor and keyboard are never touched.
#
# Found live 2026-12-02:
# - The controller must be selected first (a click), then dragged in a later event turn.
#   A press-and-drag in one go selects it and moves nothing.
# - A drag edits the key on the current frame. On a frame without a key it does nothing,
#   and it never creates a key.
# - The viewport's perspective camera has a 30 degree vertical field of view.
# - Each step needs its own turn of the event loop, so the drag is a chain of timers and
#   the caller polls for the result.
# - Cascadeur does not have to be the active window; it has to be on screen.
# - The click takes whichever controller is under it. From the front the pelvis is covered
#   by direction_controller_pelvis, so the camera is chosen where the point stands clear.

_DRAG_FOV_DEG = 30.0


def _drag_project(world, cam_pos, cam_target, rect, fov_deg=_DRAG_FOV_DEG):
    """World point (cm) to window pixels for a camera at ``cam_pos`` looking at ``cam_target``.

    ``rect`` is the viewport's ``(x, y, width, height)`` in window pixels. Returns ``None``
    for a point behind the camera.
    """
    import math

    import numpy as np

    pos = np.asarray(cam_pos, dtype=float).reshape(3)
    fwd = np.asarray(cam_target, dtype=float).reshape(3) - pos
    fwd = fwd / np.linalg.norm(fwd)
    right = np.cross(fwd, np.array([0.0, 1.0, 0.0]))
    right = right / np.linalg.norm(right)
    up = np.cross(right, fwd)
    d = np.asarray(world, dtype=float).reshape(3) - pos
    cx, cy, cz = float(d @ right), float(d @ up), float(d @ fwd)
    if cz <= 1e-6:
        return None
    x0, y0, w, h = rect
    t = math.tan(math.radians(fov_deg) / 2)
    nx, ny = cx / (cz * t * (w / h)), cy / (cz * t)
    return (x0 + (nx + 1) / 2 * w, y0 + (1 - ny) / 2 * h)


def _drag_camera_for(start, target, body=None, distance=380.0, fov_deg=_DRAG_FOV_DEG):
    """A camera that sees the move from ``start`` to ``target`` flat on, as ``(position, target)``.

    A viewport drag moves a controller in the camera's own plane, so the camera looks
    across the move: level, at right angles to it, from the side of the body the point is
    on (``body`` is the pelvis) so the body does not sit between camera and controller.
    """
    import math

    import numpy as np

    start = np.asarray(start, dtype=float).reshape(3)
    target = np.asarray(target, dtype=float).reshape(3)
    move = target - start
    up = np.array([0.0, 1.0, 0.0])
    look = np.cross(move, up)  # level, and at right angles to the move
    outward = None
    if body is not None:
        outward = start - np.asarray(body, dtype=float).reshape(3)
        outward[1] = 0.0
        if np.linalg.norm(outward) < 1.0:
            outward = None
    if np.linalg.norm(look) < 1e-6:
        # Straight up or down: any level view works. Look in from the point's own side,
        # or from the front (the character faces +Z).
        look = -outward if outward is not None else np.array([0.0, 0.0, -1.0])
    look = look / np.linalg.norm(look)
    if outward is not None and float(look @ outward) > 0:
        look = -look  # put the camera on the point's side of the body
    mid = (start + target) / 2
    # Far enough that the whole move sits in the middle 60% of the view's height.
    half = float(np.linalg.norm(move)) / 2 + 15.0
    need = half / (0.6 * math.tan(math.radians(fov_deg) / 2))
    dist = max(float(distance), need)
    return (mid - look * dist).tolist(), mid.tolist()


# Another controller this close to the click on screen may take it. Live: a controller
# right on top (under 5 px) took the click every time, and so did the pelvis direction
# controller from 10.6 px; 12 px from pelvis_AdditionalPoint was enough 3 times out of 3.
_DRAG_CLEAR_PX = 16.0
# The drag camera's distance, cm. Closer spreads neighbouring controllers apart on screen
# (about 7 px per cm at 300 in a 1133 px high viewport).
_DRAG_DISTANCES = (300.0, 200.0)
# Between two clicks, ms. A real double-click selects more than the point (3 controllers
# for a hand). Clicks made with QTest do not form one (measured live at 300 to 1200 ms:
# one controller each time), so this gap is a margin, not a proven need. It stays because
# every live result since (one controller on every click, 11 points) was taken with it.
_DRAG_CLICK_GAP_MS = 1000


def _drag_pick_camera(
    start,
    target,
    others,
    rect,
    body=None,
    distances=_DRAG_DISTANCES,
    fov_deg=_DRAG_FOV_DEG,
    avoid_looks=(),
):
    """The camera to drag from: the move in view, and no other controller under the click.

    ``others`` maps the names of the other controllers to their world positions. From a
    camera where one of them projects onto the dragged point, the click takes that one
    instead (seen live: ``direction_controller_pelvis`` covers the pelvis from the front,
    and a raised hand is covered by its own direction point from some sides). So this
    looks from all around, level and from a little above, from two distances, and keeps
    the view with the most of the move in its plane among those where the point stands
    clear. A view that sees the move end-on is no use however clear it is (the drag would
    be a few pixels long), so a covered view is scored on both.

    ``avoid_looks`` are view directions already tried: views within 40 degrees of one are
    left out.

    Returns ``position``, ``target``, ``look``, ``clearance_px`` (distance on screen to the
    nearest other controller), ``nearest`` (its name), ``in_plane`` (1.0 = the move is seen
    flat on) and ``clear``. ``None`` when every view has been ruled out.
    """
    import math

    import numpy as np

    start = np.asarray(start, dtype=float).reshape(3)
    target = np.asarray(target, dtype=float).reshape(3)
    move = target - start
    length = float(np.linalg.norm(move))
    mid = (start + target) / 2
    need = (length / 2 + 15.0) / (0.6 * math.tan(math.radians(fov_deg) / 2))
    outward = None
    if body is not None:
        outward = start - np.asarray(body, dtype=float).reshape(3)
        outward[1] = 0.0
        outward = None if np.linalg.norm(outward) < 1.0 else outward / np.linalg.norm(outward)

    first_pos, first_target = _drag_camera_for(start, target, body, distances[0], fov_deg)
    first = np.asarray(first_target, dtype=float) - np.asarray(first_pos, dtype=float)
    looks = [first / np.linalg.norm(first)]  # the flat-on view goes first and wins ties
    for pitch in (0.0, 20.0, 40.0):
        for yaw in range(0, 360, 15):
            a, e = math.radians(yaw), math.radians(pitch)
            looks.append(
                np.array([math.sin(a) * math.cos(e), -math.sin(e), math.cos(a) * math.cos(e)])
            )

    def margin(px):
        return min(
            px[0] - rect[0], rect[0] + rect[2] - px[0], px[1] - rect[1], rect[1] + rect[3] - px[1]
        )

    tried = [np.asarray(v, dtype=float) / np.linalg.norm(v) for v in avoid_looks]
    best = None
    for near, distance in enumerate(distances):
        dist = max(float(distance), need)
        for order, look in enumerate(looks):
            if any(float(look @ t) > math.cos(math.radians(40.0)) for t in tried):
                continue
            pos = mid - look * dist
            if pos[1] < 5.0:
                continue  # under the floor
            a = _drag_project(start, pos, mid, rect, fov_deg)
            b = _drag_project(target, pos, mid, rect, fov_deg)
            if a is None or b is None or margin(a) < 40 or margin(b) < 40:
                continue
            clearance, nearest = float("inf"), None
            for other, where in others.items():
                px = _drag_project(where, pos, mid, rect, fov_deg)
                if px is None:
                    continue
                d = math.hypot(px[0] - a[0], px[1] - a[1])
                if d < clearance:
                    clearance, nearest = d, other
            in_plane = 1.0
            if length > 1e-6:
                in_plane = float(np.linalg.norm(move - (move @ look) * look)) / length
            clear = clearance >= _DRAG_CLEAR_PX
            side = 0.05 if outward is not None and float(look @ outward) < 0 else 0.0
            if clear and in_plane >= 0.5:
                # Flattest view first; a level view and the farther camera win ties.
                score = 1.0 + in_plane + side - 0.02 * abs(float(look[1])) - 0.001 * near
            else:
                # Covered, or end-on: both waste the drag, so both count.
                score = min(clearance / _DRAG_CLEAR_PX, 1.0) * in_plane
            if best is None or score > best[0] + 1e-9:
                best = (
                    score,
                    {
                        "position": pos.tolist(),
                        "target": mid.tolist(),
                        "look": look.tolist(),
                        "clearance_px": None if nearest is None else round(clearance, 1),
                        "nearest": nearest,
                        "in_plane": round(in_plane, 3),
                        "clear": clear,
                        "view": order,
                        "distance": round(dist, 1),
                    },
                )
    if best is None:
        if tried:
            return None
        return {
            "position": first_pos,
            "target": first_target,
            "look": looks[0].tolist(),
            "clearance_px": None,
            "nearest": None,
            "in_plane": 1.0,
            "clear": True,
            "view": 0,
        }
    return best[1]


def _drag_other_controllers(scene, objs, name, frame):
    """World positions of the controllers a click could land on instead of ``name``."""
    mv = scene.model_viewer()
    out = {}
    for other, oid in objs.items():
        if other == name or "<->" in other:
            continue
        try:
            kind = mv.get_object_type_name(oid)
        except Exception:
            kind = None
        named = any(w in other for w in ("MainPoint", "DirectionPoint", "AdditionalPoint"))
        if kind not in ("Point", "Limb Direction") and not named and "controller" not in other:
            continue
        try:
            out[other] = _global_position(scene, oid, frame)
        except Exception:
            continue
    return out


def _drag_main_window():
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQuick import QQuickWindow

    for w in QGuiApplication.instance().topLevelWindows():
        if isinstance(w, QQuickWindow) and w.isVisible() and w.objectName() == "MainWindow":
            return w
    raise RuntimeError("Cascadeur's main window was not found")


def _drag_viewport_rect(win):
    """Window rect ``(x, y, w, h)`` of the visible 3D viewport."""
    from PySide6 import QtCore

    best = []

    def walk(item):
        if item.metaObject().className() == "view::ViewportItem" and item.isVisible():
            r = item.mapRectToScene(QtCore.QRectF(0, 0, item.width(), item.height()))
            best.append((r.x(), r.y(), r.width(), r.height()))
        for child in item.childItems():
            walk(child)

    walk(win.contentItem())
    if not best:
        raise RuntimeError("the 3D viewport was not found in Cascadeur's window")
    return best[-1]


def _drag_selection(scene):
    """The selection as ``[(kind, id, tool name)]``; AutoPosing controllers are tool objects."""
    import csc

    out = []
    for i in scene.selector().selected().ids:
        kind = type(i).__name__
        try:
            tool = csc.domain.get_tool_name(scene, i) if kind == "Tool_object_id" else None
        except Exception:
            tool = None
        out.append((kind, str(i), tool))
    return out


def _drag_item_texts(item, found, depth=0):
    """Every piece of text shown in a QML item tree (labels and buttons alike)."""
    try:
        text = item.property("text")
    except Exception:
        text = None
    if isinstance(text, str) and text.strip() and text.strip() not in found:
        found.append(text.strip())
    if depth < 40:
        for child in item.childItems():
            _drag_item_texts(child, found, depth + 1)
    return found


def _dialog_text_and_buttons(title, texts, buttons):
    """Split what a dialog shows into its message and the buttons that answer it.

    Cascadeur's message box keeps its question in an item whose class name has "Button"
    in it, so the question came back as the first button (seen live with the AutoPosing
    lock prompt). A button label is a few words on one line: anything with a line break,
    a question mark at the end, or more than 40 characters is the message. The title is
    left out of the message; a checkbox label ("Don't ask again") stays in it.
    """

    def is_message(label):
        label = str(label or "").strip()
        return "\n" in label or label.endswith("?") or len(label) > 40

    message = [" ".join(str(b).split()) for b in buttons if is_message(b)]
    real = [b for b in buttons if not is_message(b)]
    for t in texts:
        t = " ".join(str(t).split())
        if t not in real and t not in message and t != title:
            message.append(t)
    return message, real


def _drag_blocking_dialog(win):
    """The modal Cascadeur dialog that is open, if any: ``title``, ``text`` and ``buttons``.

    While one is open Qt delivers no mouse event to the main window, so a click selects
    nothing and a drag does nothing (seen live with the AutoPosing "Adjust AutoPosing lock
    state to preserve current pose?" prompt).
    """
    from PySide6.QtGui import QGuiApplication

    modal = QGuiApplication.modalWindow()
    if modal is None or modal == win:
        return None
    out = {"title": modal.title(), "text": [], "buttons": []}
    for title, qw in _quick_windows(modal.title()):
        try:
            buttons = [b.property("text") for b in _quick_buttons(qw.contentItem(), [])]
            texts = _drag_item_texts(qw.contentItem(), [])
            out["text"], out["buttons"] = _dialog_text_and_buttons(modal.title(), texts, buttons)
        except Exception:
            pass
        break
    return out


def _drag_answer_dialog(title, button):
    """Press ``button`` in the open dialog titled ``title``; how many were pressed."""
    from PySide6.QtCore import QMetaObject

    pressed = 0
    for _, qw in _quick_windows(title):
        for b in _quick_buttons(qw.contentItem(), []):
            if b.property("text") == button:
                QMetaObject.invokeMethod(b, "clicked")
                pressed += 1
                break
    return pressed


def _d_autoposing_select(params, scene):
    """Select one AutoPosing controller by its id (``tool_id``), as a click on it would."""
    import csc

    wanted = str(params.get("tool_id"))
    tid = csc.domain.Tool_object_id(wanted)
    scene.modify_with_session(
        "select AutoPosing controller",
        lambda model, update, sc, session: session.take_selector().select({tid}, tid),
    )
    selected = [i for _, i, _ in _drag_selection(scene)]
    return {"tool_id": wanted, "selected": selected, "ok": selected == [wanted]}


def _drag_window_state(win):
    from PySide6.QtGui import QGuiApplication

    visibility = str(win.visibility()).split(".")[-1]
    return {
        "dialog": _drag_blocking_dialog(win),
        "active": bool(win.isActive()),
        "exposed": bool(win.isExposed()),
        "minimized": visibility == "Minimized",
        "visibility": visibility,
        "application_state": str(QGuiApplication.applicationState()).split(".")[-1],
    }


def _drag_state():
    import builtins

    return getattr(builtins, "_marionette_drag", None)


def _drag_known_ids():
    """Point name to ``{"tool": controller id, "object": rig object id}``, learned by clicks.

    The rig object id ties an entry to one rig: another character's point of the same name
    is a different object and is looked up afresh.
    """
    import builtins

    if not hasattr(builtins, "_marionette_drag_ids"):
        builtins._marionette_drag_ids = {}
    return builtins._marionette_drag_ids


def _drag_known_id(name, object_id):
    entry = _drag_known_ids().get(name)
    return entry["tool"] if entry and entry.get("object") == object_id else None


def _d_autoposing_drag_start(params, scene):
    """Start a drag of one AutoPosing controller on the visible tab; poll the status after.

    Params: ``point`` (rig point name), ``target`` (world ``[x, y, z]``), ``steps``,
    ``set_camera`` (default true: pick the view, and put the camera back after),
    ``require_active`` (default false), ``tool_id`` (the point's own controller id when
    the caller has read it from the scene file), ``on_prompt`` (``"Yes"`` or ``"No"``).

    The first press on a frame whose pose is not what AutoPosing would predict opens
    Cascadeur's prompt "Adjust AutoPosing lock state to preserve current pose?", and while
    it is open no mouse event reaches the viewport. ``on_prompt`` is the answer given:
    ``"Yes"`` locks the posed points on this frame so the pose is kept, ``"No"`` lets the
    body snap to the prediction. Then the drag starts over. The reply says what was asked
    and answered (``prompt``).

    Cascadeur does not have to be the active window: checked live on 2026.2.3, a drag on a
    keyed frame re-posed the body 4 times out of 4 while another app had the keyboard. The
    window does have to be on screen (not minimised), with no modal dialog open, and the
    frame has to be a key: a drag on a frame without a key selects the controller and then
    does nothing.

    Before any button goes down, the click must have selected exactly one AutoPosing
    controller, and the point's own when that is known (``tool_id``, or learned from an
    earlier drag that moved the point). Otherwise the drag is tried again from another
    view, up to three views, with a pause between clicks. A selection of several
    controllers is never dragged: it carries all of them along as a block (an earlier
    version of this handler ended up with the pelvis's whole chain, 35 controllers,
    selected and lifted the body off the floor; what selected them was never pinned down).
    """
    import builtins
    import time
    from collections import deque

    import csc
    import numpy as np
    from PySide6.QtCore import QPoint, Qt, QTimer
    from PySide6.QtTest import QTest

    running = _drag_state()
    if running and not running.get("done"):
        raise RuntimeError("a drag is already running; poll autoposing_drag_status first")
    name = params.get("point")
    objs = _objects_by_name(scene)
    if name not in objs:
        raise ValueError(f"unknown point {name!r}")
    frame = int(scene.get_current_frame())
    start = np.asarray(_global_position(scene, objs[name], frame), dtype=float)
    target = np.asarray(params.get("target"), dtype=float).reshape(3)
    steps = max(4, int(params.get("steps") or 20))
    own_camera = bool(params.get("set_camera", True))
    object_id = _id_str(objs[name])
    if params.get("tool_id"):
        _drag_known_ids()[name] = {"tool": str(params["tool_id"]), "object": object_id}
    on_prompt = params.get("on_prompt") or "Yes"

    win = _drag_main_window()
    window = _drag_window_state(win)
    if window["minimized"] or not window["exposed"]:
        return {"started": False, "why": "hidden", "window": window}
    if window["dialog"]:
        return {"started": False, "why": "dialog", "window": window}
    if params.get("require_active", False) and not window["active"]:
        return {"started": False, "why": "inactive", "window": window}

    view = csc.app.get_application().current_scene()
    dvp = view.active_viewport().domain_viewport()
    dvp.set_mode_visualizers(csc.view.ViewportMode.AutoPosing)
    cs = dvp.camera_struct()
    old_cam = (
        np.asarray(cs.position, dtype=float).copy(),
        np.asarray(cs.target, dtype=float).copy(),
    )
    rect = _drag_viewport_rect(win)
    others = _drag_other_controllers(scene, objs, name, frame)
    body = None
    for pelvis in ("pelvis_MainPoint", "pelvis"):
        if pelvis in objs:
            body = _global_position(scene, objs[pelvis], frame)
            break

    state = {
        "done": False,
        "error": None,
        "point": name,
        "frame": frame,
        "start": start.tolist(),
        "target": target.tolist(),
        "window": window,
        "views_tried": 0,
        "known_controller": _drag_known_id(name, object_id),
        "learned": None,
        "log": [],
    }
    builtins._marionette_drag = state
    queue = deque()
    button = {"down": False, "at": None}
    drag_looks = []

    def look_through(cam):
        now = dvp.camera_struct()
        now.position = np.asarray(cam["position"], dtype=float)
        now.target = np.asarray(cam["target"], dtype=float)
        dvp.set_camera_struct(now)

    def pixel(world, cam):
        p = _drag_project(world, cam["position"], cam["target"], rect)
        ok = (
            p is not None
            and rect[0] + 8 <= p[0] <= rect[0] + rect[2] - 8
            and rect[1] + 8 <= p[1] <= rect[1] + rect[3] - 8
        )
        return QPoint(round(p[0]), round(p[1])) if ok else None

    def selected_ids():
        sel = _drag_selection(scene)
        state["selected"] = sel
        return [i for kind, i, tool in sel if kind == "Tool_object_id" and tool == "AutoPosing"]

    def finish(error=None):
        state["error"] = error
        if button["down"]:  # never leave Cascadeur thinking a button is held
            try:
                QTest.mouseRelease(win, Qt.LeftButton, Qt.NoModifier, button["at"])
            except Exception:
                pass
            button["down"] = False
        try:
            state["end"] = _global_position(scene, objs[name], frame)
            went = float(np.linalg.norm(np.asarray(state["end"]) - start))
            asked = float(np.linalg.norm(target - start))
            ids = [i for _, i, tool in state.get("selected") or [] if tool == "AutoPosing"]
            # One controller was selected and the point went most of the way: it is the
            # point's own. Remember it, so a later click on a neighbour is caught.
            if error is None and len(ids) == 1 and went >= max(1.0, 0.5 * asked):
                if _drag_known_id(name, object_id) is None:
                    _drag_known_ids()[name] = {"tool": ids[0], "object": object_id}
                    state["learned"] = ids[0]
        except Exception as exc:
            state["log"].append(f"could not read the point back: {exc}")
        if own_camera:
            try:
                back = dvp.camera_struct()
                back.position, back.target = old_cam
                dvp.set_camera_struct(back)
            except Exception as exc:  # the result matters more than the camera
                state["log"].append(f"camera not restored: {exc}")
        state["window_after"] = _drag_window_state(win)
        state["done"] = True

    def answer_prompt(dialog):
        """Answer Cascadeur's lock prompt and start over; ``False`` when it cannot be."""
        words = " ".join(dialog.get("text") or [])
        if state.get("prompt") or dialog.get("title") != "AutoPosing":
            finish(f"a Cascadeur dialog is open: {dialog.get('title')!r} {words}".strip())
            return False
        if on_prompt not in (dialog.get("buttons") or []) or not _drag_answer_dialog(
            dialog["title"], on_prompt
        ):
            finish(f"could not answer the AutoPosing prompt with {on_prompt!r}: {words}")
            return False
        # The question alone: the rest of the dialog's text is its "Don't ask again" box.
        question = (dialog.get("text") or [words])[0]
        state["prompt"] = {
            "text": question,
            "buttons": dialog.get("buttons"),
            "answered": on_prompt,
        }
        queue.clear()
        drag_looks.clear()
        queue.append((start_over, _DRAG_CLICK_GAP_MS))
        return True

    def start_over():
        if button["down"]:
            QTest.mouseRelease(win, Qt.LeftButton, Qt.NoModifier, button["at"])
            button["down"] = False
        # "No" lets the body snap to the prediction, so the point may have moved.
        start[:] = np.asarray(_global_position(scene, objs[name], frame), dtype=float)
        state["start"] = start.tolist()
        others.clear()
        others.update(_drag_other_controllers(scene, objs, name, frame))
        plan()

    def run():
        dialog = _drag_blocking_dialog(win)
        if dialog is not None:
            if answer_prompt(dialog):
                QTimer.singleShot(300, run)
            return
        if not queue:
            finish()
            return
        step, wait = queue.popleft()
        try:
            step()
        except Exception as exc:
            finish(f"{type(exc).__name__}: {exc}")
            return
        QTimer.singleShot(wait, run)

    # --- the drag -----------------------------------------------------------------------
    def drag_from_next_view():
        if own_camera:
            cam = _drag_pick_camera(start, target, others, rect, body, avoid_looks=drag_looks)
        else:
            cam = {"position": old_cam[0].tolist(), "target": old_cam[1].tolist()}
            cam["look"] = (
                (old_cam[1] - old_cam[0]) / np.linalg.norm(old_cam[1] - old_cam[0])
            ).tolist()
        pa = pixel(start, cam) if cam else None
        pb = pixel(target, cam) if cam else None
        if pa is None or pb is None:
            if drag_looks:
                raise RuntimeError(state.get("wrong") or "no other view shows the move")
            raise RuntimeError("the move does not fit in the viewport from this camera")
        drag_looks.append(cam["look"])
        state["views_tried"] = len(drag_looks)
        state["camera"] = {"position": list(cam["position"]), "target": list(cam["target"])}
        state["clearance_px"] = cam.get("clearance_px")
        state["nearest_controller"] = cam.get("nearest")
        state["clear"] = cam.get("clear", True)
        state["camera_distance"] = cam.get("distance")
        state["in_plane"] = cam.get("in_plane")
        state["start_px"], state["end_px"] = [pa.x(), pa.y()], [pb.x(), pb.y()]
        if own_camera:
            look_through(cam)

        def check():
            ids = selected_ids()
            own = _drag_known_id(name, object_id)
            if len(ids) == 1 and own in (None, ids[0]):
                press_and_drag(pa, pb)
                return
            if not ids:
                state["wrong"] = "the click did not select an AutoPosing controller"
            elif len(ids) > 1:
                state["wrong"] = (
                    f"the click selected {len(ids)} controllers at once (a chain); "
                    "nothing was dragged"
                )
            else:
                names = {e["tool"]: n for n, e in _drag_known_ids().items()}
                state["wrong"] = (
                    f"the click landed on another controller ({names.get(ids[0], ids[0][:8])}), "
                    f"not {name}; nothing was dragged"
                )
            if not own_camera or len(drag_looks) >= 3:
                raise RuntimeError(f"{state['wrong']} (tried {len(drag_looks)} view(s))")
            # Keep the clicks apart (see _DRAG_CLICK_GAP_MS).
            queue.appendleft((drag_from_next_view, 150))
            queue.appendleft((lambda: None, _DRAG_CLICK_GAP_MS))

        def click():
            QTest.mouseClick(win, Qt.LeftButton, Qt.NoModifier, pa)
            builtins._marionette_drag_clicked = time.monotonic()

        queue.appendleft((check, 0))
        queue.appendleft((click, 150))

    def press_and_drag(pa, pb):
        def press():
            QTest.mousePress(win, Qt.LeftButton, Qt.NoModifier, pa)
            button["down"], button["at"] = True, pb

        def release():
            QTest.mouseRelease(win, Qt.LeftButton, Qt.NoModifier, pb)
            button["down"] = False

        moves = [(lambda: QTest.mouseMove(win, pa), 30), (press, 80)]
        for i in range(1, steps + 1):
            t = i / steps
            p = QPoint(round(pa.x() + (pb.x() - pa.x()) * t), round(pa.y() + (pb.y() - pa.y()) * t))
            moves.append((lambda p=p: QTest.mouseMove(win, p), 25))
        moves.append((release, 300))
        queue.extendleft(reversed(moves))

    def plan():
        # Keep this click apart from the last one (an earlier pass of the same move, say):
        # see _DRAG_CLICK_GAP_MS.
        since = (time.monotonic() - getattr(builtins, "_marionette_drag_clicked", 0.0)) * 1000.0
        if since < _DRAG_CLICK_GAP_MS:
            queue.append((lambda: None, int(_DRAG_CLICK_GAP_MS - since)))
        queue.append((drag_from_next_view, 150))  # 150 ms: let the viewport take the camera

    plan()
    QTimer.singleShot(0, run)
    return {"started": True, "known_controller": _drag_known_id(name, object_id)}


def _d_autoposing_drag_status(params, scene):
    """The running or last drag: ``done``, ``error``, where the point started and ended."""
    state = _drag_state()
    if state is None:
        return {"done": True, "error": "no drag has been started"}
    return {k: v for k, v in state.items()}


def _d_window_state(params, scene):
    """Cascadeur's window state. A drag needs it on screen, not active or in front."""
    return _drag_window_state(_drag_main_window())


_HANDLERS.update(
    {
        "autoposing_drag_start": _d_autoposing_drag_start,
        "autoposing_select": _d_autoposing_select,
        "autoposing_drag_status": _d_autoposing_drag_status,
        "window_state": _d_window_state,
    }
)
