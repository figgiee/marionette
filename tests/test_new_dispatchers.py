"""Tests for the v0.2 dispatcher expansion.

Covers: save_scene, load_scene, new_scene, object_hierarchy,
object_transform_get, object_attributes_list, layer_visible_set,
layer_locked_set, object_delete, object_duplicate, viewport_screenshot,
frame_set (rewritten in v0.2 to use modify_update_with_session).

These tests run against the conftest-installed csc MagicMock, so they
verify the routing + parameter-passing without needing a real Cascadeur.
"""

from __future__ import annotations

import os
from unittest.mock import MagicMock

import pytest

from .runtime_loader import runtime as _dispatchers

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _scene_with_objects(*pairs):
    """Build a fake scene whose model_viewer yields objects with given names.

    pairs: iterable of (oid, name, type_name) tuples.
    """
    scene = MagicMock(name="scene")
    mv = scene.model_viewer.return_value
    oids = [oid for oid, _, _ in pairs]
    names = {oid: name for oid, name, _ in pairs}
    types = {oid: tn for oid, _, tn in pairs}
    mv.get_objects.return_value = oids
    mv.get_object_name.side_effect = lambda oid: names.get(oid)
    mv.get_object_type_name.side_effect = lambda oid: types.get(oid)
    scene.layers_viewer.return_value.all_layer_ids.return_value = []
    return scene


def _run_mod_immediately(scene, attr_name):
    """Make scene.<attr_name>(label, mod) call mod with mock args immediately."""

    def _call(label, mod):
        # Inspect mod's expected arg count and pass MagicMocks accordingly.
        import inspect

        sig = inspect.signature(mod)
        argc = len(sig.parameters)
        mod(*(MagicMock() for _ in range(argc)))

    getattr(scene, attr_name).side_effect = _call


# ---------------------------------------------------------------------------
# Scene file I/O
# ---------------------------------------------------------------------------


def test_save_scene_requires_string_path(fake_scene):
    with pytest.raises(ValueError, match="path"):
        _dispatchers._d_save_scene({}, fake_scene)
    with pytest.raises(ValueError, match="path"):
        _dispatchers._d_save_scene({"path": ""}, fake_scene)


def test_save_scene_normalizes_backslashes(csc_mock, fake_scene, monkeypatch):
    target = r"C:\fake\out.casc"
    app = csc_mock.app.get_application.return_value
    dsm = app.get_data_source_manager.return_value
    dsm.save_scene.return_value = None
    # No real file I/O: the sandbox cannot provision writable test temp dirs.
    monkeypatch.setattr(_dispatchers.os.path, "exists", lambda p: True)
    monkeypatch.setattr(_dispatchers.os.path, "getsize", lambda p: 1234)
    monkeypatch.setattr(_dispatchers.os, "makedirs", lambda *a, **k: None)
    out = _dispatchers._d_save_scene({"path": target}, fake_scene)
    assert out["path"] == target.replace("\\", "/")
    assert out["saved"] is True
    assert "method" in out


def test_load_scene_rejects_missing_file(fake_scene, monkeypatch):
    monkeypatch.setattr(_dispatchers.os.path, "exists", lambda p: False)
    with pytest.raises(ValueError, match="not found"):
        _dispatchers._d_load_scene({"path": r"C:\fake\does_not_exist.casc"}, fake_scene)


def test_load_scene_calls_dsm(csc_mock, fake_scene, monkeypatch):
    monkeypatch.setattr(_dispatchers.os.path, "exists", lambda p: True)
    out = _dispatchers._d_load_scene({"path": r"C:\fake\real.casc"}, fake_scene)
    assert out["loaded"] is True
    assert "method" in out


def test_new_scene_invokes_scene_manager(csc_mock, fake_scene):
    out = _dispatchers._d_new_scene({}, fake_scene)
    assert out["created"] is True
    assert "method" in out
    assert csc_mock.app.get_application.return_value.get_scene_manager.called


# ---------------------------------------------------------------------------
# Object hierarchy + transforms
# ---------------------------------------------------------------------------


def test_object_hierarchy_lists_all_objects(fake_scene):
    scene = _scene_with_objects(
        ("oid-1", "pelvis", "Joint"),
        ("oid-2", "pelvis_Box", "Box"),
    )
    out = _dispatchers._d_object_hierarchy({}, scene)
    assert out["count"] == 2
    names = [o["name"] for o in out["objects"]]
    assert "pelvis" in names and "pelvis_Box" in names


def test_object_transform_get_rejects_missing_name(fake_scene):
    with pytest.raises(ValueError, match="object_name"):
        _dispatchers._d_object_transform_get({}, fake_scene)


def test_object_transform_get_404s_on_unknown(fake_scene):
    scene = _scene_with_objects(("oid-1", "pelvis_Box", "Box"))
    with pytest.raises(ValueError, match="not found"):
        _dispatchers._d_object_transform_get({"object_name": "nope"}, scene)


def test_object_transform_get_routes_through_modify_update(fake_scene):
    scene = _scene_with_objects(("oid-1", "pelvis_Box", "Box"))
    _run_mod_immediately(scene, "modify_update")
    out = _dispatchers._d_object_transform_get({"object_name": "pelvis_Box", "frame": 5}, scene)
    assert out["object"] == "pelvis_Box"
    assert out["frame"] == 5
    scene.modify_update.assert_called_once()


def test_object_attributes_list_rejects_missing_name(fake_scene):
    with pytest.raises(ValueError, match="object_name"):
        _dispatchers._d_object_attributes_list({}, fake_scene)


# ---------------------------------------------------------------------------
# Layer ops
# ---------------------------------------------------------------------------


def test_layer_visible_set_404s_on_unknown_layer(fake_scene):
    with pytest.raises(ValueError, match="layer_id"):
        _dispatchers._d_layer_visible_set({"layer_id": "ghost", "visible": True}, fake_scene)


def test_layer_visible_set_requires_layer_id(fake_scene):
    with pytest.raises(ValueError, match="layer_id"):
        _dispatchers._d_layer_visible_set({"visible": True}, fake_scene)


def test_layer_locked_set_requires_layer_id(fake_scene):
    with pytest.raises(ValueError, match="layer_id"):
        _dispatchers._d_layer_locked_set({"locked": True}, fake_scene)


# ---------------------------------------------------------------------------
# Object edit
# ---------------------------------------------------------------------------


def test_object_delete_requires_name(fake_scene):
    with pytest.raises(ValueError, match="object_name"):
        _dispatchers._d_object_delete({}, fake_scene)


def test_object_delete_404s_on_unknown(fake_scene):
    scene = _scene_with_objects(("oid-1", "head_Box", "Box"))
    with pytest.raises(ValueError, match="not found"):
        _dispatchers._d_object_delete({"object_name": "nope"}, scene)


def test_object_delete_uses_verified_model_editor(fake_scene):
    scene = _scene_with_objects(("oid-1", "head_Box", "Box"))
    model = MagicMock(name="model")
    updater = MagicMock(name="scene_updater")

    def _call(label, mod):
        # csc.model.ModelEditor.delete_objects(set[ObjectId]) + SceneUpdater calls
        mod(model, MagicMock(), updater)

    scene.modify_update.side_effect = _call
    out = _dispatchers._d_object_delete({"object_name": "head_Box"}, scene)
    assert out["obj_id"] == "oid-1"
    assert out["method"] == "ModelEditor.delete_objects"
    model.delete_objects.assert_called_once_with({"oid-1"})
    updater.generate_update.assert_called_once()
    updater.run_update.assert_called_once()


def test_object_duplicate_requires_name(fake_scene):
    with pytest.raises(ValueError, match="object_name"):
        _dispatchers._d_object_duplicate({}, fake_scene)


def test_object_duplicate_404s_on_unknown(fake_scene):
    scene = _scene_with_objects(("oid-1", "head_Box", "Box"))
    with pytest.raises(ValueError, match="not found"):
        _dispatchers._d_object_duplicate({"object_name": "ghost"}, scene)


# ---------------------------------------------------------------------------
# Viewport screenshot
# ---------------------------------------------------------------------------


def test_screenshot_auto_generates_path(csc_mock, fake_scene, monkeypatch):
    # When path is omitted, dispatcher auto-generates a temp path.
    monkeypatch.setattr(_dispatchers.os.path, "exists", lambda p: True)
    monkeypatch.setattr(_dispatchers.os.path, "getsize", lambda p: 2048)
    monkeypatch.setattr(_dispatchers.os, "makedirs", lambda *a, **k: None)
    out = _dispatchers._d_viewport_screenshot({}, fake_scene)
    assert out["path"].endswith(".png")
    assert "marionette_screenshot_" in out["path"]
    assert out["method"] == "RenderToFile.take_image"
    # csc.tools.RenderToFile.take_image(scene_view, RenderParameters, file_name)
    app = csc_mock.app.get_application.return_value
    tool = app.get_tools_manager.return_value.get_tool.return_value
    args, _kwargs = tool.take_image.call_args
    assert len(args) == 3
    assert args[2] == out["path"]


def test_screenshot_returns_method_used(csc_mock, fake_scene, monkeypatch):
    target = r"C:\fake\shot.png"
    monkeypatch.setattr(_dispatchers.os.path, "exists", lambda p: True)
    monkeypatch.setattr(_dispatchers.os.path, "getsize", lambda p: 123)
    monkeypatch.setattr(_dispatchers.os, "makedirs", lambda *a, **k: None)
    out = _dispatchers._d_viewport_screenshot({"path": target}, fake_scene)
    assert out["path"] == target.replace("\\", "/")
    assert out["method"] == "RenderToFile.take_image"
    assert out["exists"] is True


def test_screenshot_reports_async_render_when_file_missing(csc_mock, fake_scene, monkeypatch):
    # Cascadeur renders asynchronously: take_image returning is not proof the file
    # exists yet, so the handler reports the render as started and the MCP tool
    # layer polls for the file.
    target = r"C:\fake\shot.png"
    monkeypatch.setattr(_dispatchers.os.path, "exists", lambda p: False)
    monkeypatch.setattr(_dispatchers.os, "makedirs", lambda *a, **k: None)
    out = _dispatchers._d_viewport_screenshot({"path": target}, fake_scene)
    assert out["render_started"] is True
    assert out["exists"] is False


# ---------------------------------------------------------------------------
# frame_set (v0.2 rewrite)
# ---------------------------------------------------------------------------


def test_frame_set_calls_scene_set_current_frame(fake_scene):
    # Live-verified 2026.2.3 API: a direct csc.domain.Scene.set_current_frame(int).
    fake_scene.get_current_frame.return_value = 7
    out = _dispatchers._d_frame_set({"frame": 7}, fake_scene)
    fake_scene.set_current_frame.assert_called_once_with(7)
    assert out == {"requested": 7, "current_frame": 7}


# ---------------------------------------------------------------------------
# Sanity — handlers registered
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "save_scene",
        "load_scene",
        "new_scene",
        "object_hierarchy",
        "object_transform_get",
        "object_attributes_list",
        "layer_visible_set",
        "layer_locked_set",
        "object_delete",
        "object_duplicate",
        "viewport_screenshot",
        # v0.3-style adds (still in v0.2 release)
        "layer_add",
        "layer_delete",
        "undo",
        "redo",
        "bake_range",
        # v0.3 round 2
        "selection_filter",
        "active_layer_get",
        "active_layer_set",
        # v0.4
        "keyframe_add",
        "keyframe_remove",
        "controller_scale_set",
        # v0.5
        "selection_extend",
        "selection_subtract",
        "telemetry_read_range",
    ],
)
def test_new_handler_registered(name):
    assert name in _dispatchers._HANDLERS, f"missing handler: {name}"
    assert callable(_dispatchers._HANDLERS[name])


def test_handler_count_at_least_44():
    # v0.1=19, v0.2+=16, v0.3+=3, v0.4+=3, v0.5+=3 = 44.
    assert len(_dispatchers._HANDLERS) >= 44, (
        f"expected 44+ handlers, got {len(_dispatchers._HANDLERS)}: "
        f"{sorted(_dispatchers._HANDLERS)}"
    )


# ---------------------------------------------------------------------------
# Layer add/delete + undo/redo + bake_range
# ---------------------------------------------------------------------------


def test_layer_add_requires_name(fake_scene):
    with pytest.raises(ValueError, match="name"):
        _dispatchers._d_layer_add({}, fake_scene)


def test_layer_add_runs_modify_with_session(fake_scene):
    _run_mod_immediately(fake_scene, "modify_with_session")
    out = _dispatchers._d_layer_add({"name": "Body"}, fake_scene)
    assert out["name"] == "Body"
    fake_scene.modify_with_session.assert_called_once()


def test_layer_delete_requires_layer_id(fake_scene):
    with pytest.raises(ValueError, match="layer_id"):
        _dispatchers._d_layer_delete({}, fake_scene)


def test_layer_delete_404s_unknown_id(fake_scene):
    with pytest.raises(ValueError, match="not found"):
        _dispatchers._d_layer_delete({"layer_id": "ghost"}, fake_scene)


def test_undo_invokes_scene_undo(csc_mock, fake_scene):
    out = _dispatchers._d_undo({}, fake_scene)
    assert out["invoked"] == "Scene.Undo"
    am = csc_mock.app.get_application.return_value.get_action_manager.return_value
    am.call_action.assert_called_with("Scene.Undo")


def test_redo_invokes_scene_redo(csc_mock, fake_scene):
    out = _dispatchers._d_redo({}, fake_scene)
    assert out["invoked"] == "Scene.Redo"
    am = csc_mock.app.get_application.return_value.get_action_manager.return_value
    am.call_action.assert_called_with("Scene.Redo")


def test_bake_range_requires_layer_id(fake_scene):
    with pytest.raises(ValueError, match="layer_id"):
        _dispatchers._d_bake_range({"frame_start": 0, "frame_end": 10}, fake_scene)


def test_bake_range_rejects_inverted_range(fake_scene):
    with pytest.raises(ValueError, match="frame_end"):
        _dispatchers._d_bake_range(
            {"layer_id": "x", "frame_start": 30, "frame_end": 10}, fake_scene
        )


def test_bake_range_404s_unknown_layer(fake_scene):
    with pytest.raises(ValueError, match="not found"):
        _dispatchers._d_bake_range(
            {"layer_id": "ghost", "frame_start": 0, "frame_end": 5}, fake_scene
        )


# ---------------------------------------------------------------------------
# selection_filter
# ---------------------------------------------------------------------------


def test_selection_filter_requires_pattern(fake_scene):
    with pytest.raises(ValueError, match="pattern"):
        _dispatchers._d_selection_filter({}, fake_scene)


def test_selection_filter_rejects_bad_mode(fake_scene):
    with pytest.raises(ValueError, match="mode"):
        _dispatchers._d_selection_filter({"pattern": "foo", "mode": "bogus"}, fake_scene)


def test_selection_filter_contains(fake_scene):
    scene = _scene_with_objects(
        ("o1", "pelvis_Box", "Box"),
        ("o2", "foot_Box_l", "Box"),
        ("o3", "head", "Joint"),
        ("o4", "head_Box", "Box"),
    )
    _run_mod_immediately(scene, "modify_with_session")
    out = _dispatchers._d_selection_filter({"pattern": "_Box"}, scene)
    assert out["matched_count"] == 3
    assert set(out["matched_names"]) == {"pelvis_Box", "foot_Box_l", "head_Box"}


def test_selection_filter_prefix(fake_scene):
    scene = _scene_with_objects(
        ("o1", "foot_Box_l", "Box"),
        ("o2", "foot_Box_r", "Box"),
        ("o3", "pelvis_Box", "Box"),
    )
    _run_mod_immediately(scene, "modify_with_session")
    out = _dispatchers._d_selection_filter({"pattern": "foot_", "mode": "prefix"}, scene)
    assert out["matched_count"] == 2
    assert set(out["matched_names"]) == {"foot_Box_l", "foot_Box_r"}


def test_selection_filter_suffix(fake_scene):
    scene = _scene_with_objects(
        ("o1", "foot_Box_l", "Box"),
        ("o2", "foot_Box_r", "Box"),
        ("o3", "pelvis_Box", "Box"),
    )
    _run_mod_immediately(scene, "modify_with_session")
    out = _dispatchers._d_selection_filter({"pattern": "_l", "mode": "suffix"}, scene)
    assert out["matched_count"] == 1
    assert out["matched_names"] == ["foot_Box_l"]


def test_selection_filter_regex(fake_scene):
    scene = _scene_with_objects(
        ("o1", "foot_Box_l", "Box"),
        ("o2", "foot_Box_r", "Box"),
        ("o3", "head_Box", "Box"),
    )
    _run_mod_immediately(scene, "modify_with_session")
    out = _dispatchers._d_selection_filter({"pattern": r"foot_Box_[lr]", "mode": "regex"}, scene)
    assert out["matched_count"] == 2


# ---------------------------------------------------------------------------
# active_layer get/set
# ---------------------------------------------------------------------------


def test_active_layer_set_requires_layer_id(fake_scene):
    with pytest.raises(ValueError, match="layer_id"):
        _dispatchers._d_active_layer_set({}, fake_scene)


def test_active_layer_set_404s_unknown(fake_scene):
    with pytest.raises(ValueError, match="not found"):
        _dispatchers._d_active_layer_set({"layer_id": "ghost"}, fake_scene)


def test_active_layer_get_returns_structure(fake_scene):
    out = _dispatchers._d_active_layer_get({}, fake_scene)
    # Structure check: always has these keys even if no resolve method exists.
    assert "active_layer_id" in out
    assert "active_layer_name" in out


# ---------------------------------------------------------------------------
# keyframe_add / keyframe_remove / controller_scale_set (v0.4)
# ---------------------------------------------------------------------------


def test_keyframe_add_requires_layer_id(fake_scene):
    with pytest.raises(ValueError, match="layer_id"):
        _dispatchers._d_keyframe_add({"frame": 0}, fake_scene)


def test_keyframe_add_404s_unknown_layer(fake_scene):
    with pytest.raises(ValueError, match="not found"):
        _dispatchers._d_keyframe_add({"layer_id": "ghost", "frame": 0}, fake_scene)


def test_keyframe_remove_requires_layer_id(fake_scene):
    with pytest.raises(ValueError, match="layer_id"):
        _dispatchers._d_keyframe_remove({"frame": 0}, fake_scene)


def test_keyframe_remove_404s_unknown_layer(fake_scene):
    with pytest.raises(ValueError, match="not found"):
        _dispatchers._d_keyframe_remove({"layer_id": "ghost", "frame": 0}, fake_scene)


def test_controller_scale_set_requires_controller(fake_scene):
    with pytest.raises(ValueError, match="controller_id"):
        _dispatchers._d_set_controller_scale({"frame": 0, "scale": [1, 1, 1]}, fake_scene)


def test_controller_scale_set_requires_scale_param(fake_scene):
    with pytest.raises(ValueError, match="scale"):
        _dispatchers._d_set_controller_scale(
            {"controller_id": "pelvis_Box", "frame": 0}, fake_scene
        )


def test_controller_scale_set_404s_unknown_controller(fake_scene):
    with pytest.raises(ValueError, match="not found"):
        _dispatchers._d_set_controller_scale(
            {"controller_id": "nope", "frame": 0, "scale": [1.0, 1.0, 1.0]},
            fake_scene,
        )


# ---------------------------------------------------------------------------
# selection_extend / selection_subtract / telemetry_read_range (v0.5)
# ---------------------------------------------------------------------------


def test_selection_extend_requires_list(fake_scene):
    with pytest.raises(ValueError, match="object_names"):
        _dispatchers._d_selection_extend({"object_names": "not a list"}, fake_scene)


def test_selection_extend_reports_missing(fake_scene):
    scene = _scene_with_objects(("o1", "pelvis_Box", "Box"))
    _run_mod_immediately(scene, "modify_with_session")
    out = _dispatchers._d_selection_extend({"object_names": ["pelvis_Box", "ghost_Box"]}, scene)
    assert "pelvis_Box" in out["added"]
    assert "ghost_Box" in out["missing"]


def test_selection_subtract_requires_list(fake_scene):
    with pytest.raises(ValueError, match="object_names"):
        _dispatchers._d_selection_subtract({"object_names": 123}, fake_scene)


def test_selection_subtract_reports_missing(fake_scene):
    scene = _scene_with_objects(("o1", "pelvis_Box", "Box"))
    _run_mod_immediately(scene, "modify_with_session")
    out = _dispatchers._d_selection_subtract({"object_names": ["pelvis_Box", "ghost_Box"]}, scene)
    assert "pelvis_Box" in out["removed"]
    assert "ghost_Box" in out["missing"]


def test_telemetry_read_range_requires_controllers(fake_scene):
    with pytest.raises(ValueError, match="controller_ids"):
        _dispatchers._d_telemetry_read_range({"frame_start": 0, "frame_end": 10}, fake_scene)


def test_telemetry_read_range_rejects_bad_step(fake_scene):
    with pytest.raises(ValueError, match="step"):
        _dispatchers._d_telemetry_read_range(
            {"controller_ids": ["foo"], "frame_start": 0, "frame_end": 10, "step": 0},
            fake_scene,
        )


def test_telemetry_read_range_rejects_inverted_range(fake_scene):
    with pytest.raises(ValueError, match="frame_end"):
        _dispatchers._d_telemetry_read_range(
            {"controller_ids": ["foo"], "frame_start": 30, "frame_end": 10},
            fake_scene,
        )


def test_telemetry_read_range_uses_step(fake_scene):
    """A step of 5 across [0, 20] should sample frames [0, 5, 10, 15, 20]."""
    scene = _scene_with_objects(("o1", "pelvis_Box", "Box"))
    _run_mod_immediately(scene, "modify_update")
    out = _dispatchers._d_telemetry_read_range(
        {"controller_ids": ["pelvis_Box"], "frame_start": 0, "frame_end": 20, "step": 5},
        scene,
    )
    assert out["frames"] == [0, 5, 10, 15, 20]


# os import used above for path joins in fixtures
_ = os
