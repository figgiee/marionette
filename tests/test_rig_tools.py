"""Offline tests for hands, feet, fingers, settings panels and the action catalogue."""

from __future__ import annotations

import json

import pytest

from marionette_mcp import pipeline_tools as pt
from marionette_mcp import rig_tools as rt


class Recorder:
    def __init__(self, replies=None):
        self.calls = []
        self.replies = replies or {}

    def __call__(self, command, **params):
        self.calls.append((command, params))
        reply = self.replies.get(command, {})
        return reply(params) if callable(reply) else reply


def test_finger_keys_shapes():
    keys = rt.finger_keys("l", "fist")
    assert len(keys) == 15
    assert keys["index_02_Box_l"] == [0.0, 0.0, 95.0]
    assert keys["thumb_01_Box_l"] == [0.0, 0.0, 35.0]
    spread = rt.finger_keys("r", curl=[0, 0, 0], spread=10)
    assert spread["index_01_Box_r"][1] == -15.0 and spread["pinky_01_Box_r"][1] == 15.0
    assert spread["index_02_Box_r"][1] == 0.0
    point = rt.finger_keys("l", "point")
    assert point["index_02_Box_l"][2] == 0.0 and point["middle_02_Box_l"][2] == 95.0


def test_finger_keys_rejects_bad_input():
    with pytest.raises(ValueError, match="side"):
        rt.finger_keys("x", "fist")
    with pytest.raises(ValueError, match="grip_edge"):
        rt.finger_keys("l", "claw")


def _rig(names):
    return {"objects": [{"name": n} for n in names]}


UNREAL_HAND = [
    f"{f}_{s}_Box_{side}"
    for side in "lr"
    for f in ("thumb", "index", "middle", "ring", "pinky")
    for s in ("01", "02", "03")
]
CASCY_HAND = [
    f"f_{f}{s}_Box_{side}"
    for side in "lr"
    for f in ("thumb", "index", "middle", "ring", "pinky")
    for s in (1, 2, 3)
]


def test_pose_fingers_uses_shipped_rest(monkeypatch):
    rec = Recorder(
        {
            "objects_list": _rig(UNREAL_HAND + ["hand_Box_l", "pelvis_MainPoint"]),
            "local_rotation_keys_set": {"frames": 1, "values": 15},
        }
    )
    monkeypatch.setattr(pt, "_call", rec)
    out = rt.pose_fingers("l", [4], preset="relaxed")
    _, params = rec.calls[-1]
    assert set(params["keys"]) == {"4"} and len(params["base_quaternions"]) == 15
    assert "index_02_Box_l" in params["keys"]["4"]
    assert out["controllers"] == 15 and out["measured_from"] == "ue5_quinn"


def test_pose_fingers_finds_cascys_finger_names(monkeypatch):
    # Live on the Cascy sample: its fingers are f_index1_Box_l, not index_01_Box_l, so
    # pose_fingers keyed nothing and the hands stayed splayed through a whole walk.
    rec = Recorder(
        {
            "objects_list": _rig(CASCY_HAND + ["hand_Box_l", "f_index1_MainPoint_l"]),
            "local_rotation_keys_set": {"frames": 2, "values": 15},
        }
    )
    monkeypatch.setattr(pt, "_call", rec)
    out = rt.pose_fingers("l", [0, 24], curl=[20, 25, 15], thumb=[12, 8, 5])
    _, params = rec.calls[-1]
    keys = params["keys"]["24"]
    assert len(keys) == 15 and keys["f_index2_Box_l"] == [0.0, 0.0, 25.0]
    assert keys["f_thumb1_Box_l"] == [0.0, 0.0, 12.0]
    # Cascy's own rest pose ships (captured live from the untouched sample), so every key
    # is absolute and a second call cannot stack on the first.
    assert out["measured_from"] == "cascy" and "note" not in out
    assert set(params["base_quaternions"]) == set(keys)


def test_pose_fingers_on_an_unknown_rig_builds_on_the_base_frame(monkeypatch):
    names = [n.replace("_Box_", "_ctrl_Box_").replace("_0", "_") for n in UNREAL_HAND]
    names = ["rig_" + n.replace("_ctrl_Box_", "_Box_") for n in names]  # rig_index_1_Box_l
    rec = Recorder(
        {"objects_list": _rig(names), "local_rotation_keys_set": {"frames": 1, "values": 15}}
    )
    monkeypatch.setattr(pt, "_call", rec)
    out = rt.pose_fingers("l", [0], curl=[20, 25, 15])
    _, params = rec.calls[-1]
    # No shipped rest pose fits: the angles go on top of the base frame's hand.
    assert "base_quaternions" not in params
    assert out["measured_from"] == "the hand at frame 0"
    # Live: a second call after frame 0 was keyed stacked the curl. The reply says so.
    assert "the curl stacks" in out["note"] and "capture_finger_rest" in out["note"]


def test_pose_fingers_takes_a_captured_rest_on_any_naming(monkeypatch, tmp_path):
    rest = tmp_path / "cascy_fingers_rest.json"
    canonical = [n for n in UNREAL_HAND]
    rest.write_text(json.dumps({"quaternions": {n: [0, 0, 0, 1] for n in canonical}}))
    rec = Recorder(
        {"objects_list": _rig(CASCY_HAND), "local_rotation_keys_set": {"frames": 1, "values": 15}}
    )
    monkeypatch.setattr(pt, "_call", rec)
    out = rt.pose_fingers("r", [4], curl=[20, 25, 15], rest_file=str(rest))
    _, params = rec.calls[-1]
    # The file is in this module's names; the keys go to the rig's own controllers.
    assert set(params["base_quaternions"]) == set(params["keys"]["4"])
    assert "f_pinky3_Box_r" in params["base_quaternions"]
    assert out["measured_from"] == str(rest) and "note" not in out


def test_pose_fingers_says_what_the_rig_calls_its_fingers(monkeypatch):
    rec = Recorder({"objects_list": _rig(["Finger1_Box_L", "hand_Box_l"])})
    monkeypatch.setattr(pt, "_call", rec)
    with pytest.raises(ValueError, match="no finger controller for index_01_Box_l.*Finger1_Box_L"):
        rt.pose_fingers("l", [0], preset="relaxed")
    assert [c for c, _ in rec.calls] == ["objects_list"]


def test_capture_finger_rest_saves_under_one_naming(monkeypatch, tmp_path):
    rec = Recorder(
        {
            "objects_list": _rig(CASCY_HAND),
            "local_rotations_get": lambda p: {
                "quaternions": {n: [0, 0, 0, 1] for n in p["object_names"]}
            },
        }
    )
    monkeypatch.setattr(pt, "_call", rec)
    out = rt.capture_finger_rest(str(tmp_path / "cascy_fingers_rest.json"))
    saved = json.loads((tmp_path / "cascy_fingers_rest.json").read_text())["quaternions"]
    assert out["controllers"] == 30 and "pinky_03_Box_r" in saved


def test_action_catalogue_and_filter():
    data = rt.list_actions("FixFoot")
    assert "View.FixFoot" in data["actions"]
    assert all("fixfoot" in a.lower() for a in data["actions"])
    assert rt.list_actions()["count"] > 150


def test_run_action_reports_unknown_id(monkeypatch, tmp_path):
    log = tmp_path / "cascadeur_log.log"
    log.write_text("start\n")
    monkeypatch.setattr(pt, "CASCADEUR_LOG", log)

    def call_action(params):
        with log.open("a") as f:
            message = "Action manager does not contain id: " + params["action_id"]
            f.write(f"ERROR [action_manager.cpp:31] {message}\n")
            f.write(
                " =============== Backtrace: =================\n 9# PyMapping_Check in python311\n"
            )
        return {}

    rec = Recorder({"call_action": call_action, "dialogs_list": {"dialogs": []}})
    monkeypatch.setattr(pt, "_call", rec)
    out = rt.run_action("Nope.Missing", wait_sec=0)
    assert out["exists"] is False
    assert all("Backtrace" not in line and "#" not in line.split()[0] for line in out["log"])


def test_set_point_physics_keys_run_edges(monkeypatch):
    rec = Recorder({"behaviour_set": {"written": {}, "readback": {}}})
    monkeypatch.setattr(pt, "_call", rec)
    rt.set_point_physics(
        ["hand_MainPoint_l"],
        "AutoPhysicsApply",
        "keep_global_translation",
        1.0,
        frames=[3, 4, 5, 9, 10],
    )
    keys = [p for c, p in rec.calls if c == "keys_add"]
    # The boundary keys hold the pose already there, so they do not count as an edit.
    assert keys == [{"frames": [3, 6, 9, 11], "_ledger_edit": False}]
    sets = [p for c, p in rec.calls if c == "behaviour_set"]
    assert sets[0]["frames"] == [3, 4, 5, 9, 10]


def test_set_point_physics_adds_no_key_past_the_clip_end(monkeypatch):
    rec = Recorder(
        {"behaviour_set": {"written": {}, "readback": {}}, "scene_timing": {"frames": 49}}
    )
    monkeypatch.setattr(pt, "_call", rec)
    rt.set_point_physics(
        ["hand_MainPoint_l"],
        "AutoPhysicsApply",
        "keep_global_translation",
        1.0,
        frames=[0, 48],
    )
    keys = [p for c, p in rec.calls if c == "keys_add"]
    # Frame 49 does not exist in a 49-frame clip (0..48): no key there.
    assert keys == [{"frames": [0, 1, 48], "_ledger_edit": False}]


def test_setup_contacts_sets_keep_weights_on_and_off(monkeypatch):
    replies = {
        "fulcrum_spans_set": {
            "frames": 10,
            "readback": {"foot_MainPoint_l": [[2, 4]]},
            "no_fulcrum_behaviour": [],
        },
        "scene_timing": {"frames": 10},
        "behaviours_get": lambda p: {"objects": {p["object_names"][0]: {}}},
        "behaviour_set": {"written": {}, "readback": {}},
    }
    rec = Recorder(replies)
    monkeypatch.setattr(pt, "_call", rec)
    rt.setup_contacts({"foot_MainPoint_l": [[2, 4]]}, keep_rotation=1.0, collision_radius=3.0)
    sets = [p for c, p in rec.calls if c == "behaviour_set"]
    on = [p for p in sets if p["property"] == "keep_global_translation" and p["value"] == 1.0][0]
    off = [p for p in sets if p["property"] == "keep_global_translation" and p["value"] == 0.0][0]
    assert on["frames"] == [2, 3, 4] and off["frames"] == [0, 1, 5, 6, 7, 8, 9]
    assert any(p["property"] == "keep_global_rotation" for p in sets)
    assert any(
        p["behaviour"] == "FulcrumPoint" and p["property"] == "collision_radius" for p in sets
    )


def test_setup_contacts_maps_unreal_names_onto_a_cascadeur_rig(monkeypatch):
    """A model asked for ball_MainPoint_l on Cascy, whose toe point is toe_MainPoint_l."""
    replies = {
        "objects_list": {"objects": [{"name": "foot_MainPoint_l"}, {"name": "toe_MainPoint_l"}]},
        "fulcrum_spans_set": {"frames": 10, "readback": {}, "no_fulcrum_behaviour": []},
        "scene_timing": {"frames": 10},
        "behaviours_get": lambda p: {"objects": {p["object_names"][0]: {}}},
        "behaviour_set": {"written": {}, "readback": {}},
    }
    rec = Recorder(replies)
    monkeypatch.setattr(pt, "_call", rec)
    out = rt.setup_contacts({"foot_MainPoint_l": [[2, 4]], "ball_MainPoint_l": [[2, 4]]})
    assert out["renamed"] == {"ball_MainPoint_l": "toe_MainPoint_l"}
    named = {p["object_names"][0] for c, p in rec.calls if c == "behaviour_set"}
    assert named == {"foot_MainPoint_l", "toe_MainPoint_l"}


def test_inapp_new_handlers_registered():
    from tests.runtime_loader import runtime

    for name in (
        "behaviours_get",
        "behaviour_set",
        "local_rotation_keys_set",
        "local_rotations_get",
        "settings_panel_get",
        "settings_panel_set",
        "timeline_select",
        "dialogs_list",
        "dialog_answer",
        "keys_add",
    ):
        assert name in runtime._HANDLERS


def test_setup_contacts_with_an_empty_span_list_turns_the_contact_off(monkeypatch):
    replies = {
        "fulcrum_spans_set": {"frames": 6, "readback": {"hand_MainPoint_l": []}},
        "scene_timing": {"frames": 6},
        "behaviours_get": lambda p: {"objects": {p["object_names"][0]: {}}},
        "behaviour_set": {"written": {}, "readback": {}},
    }
    rec = Recorder(replies)
    monkeypatch.setattr(pt, "_call", rec)
    rt.setup_contacts({"hand_MainPoint_l": []}, keep_rotation=1.0, collision_radius=3.0)
    sets = [p for c, p in rec.calls if c == "behaviour_set"]
    # Released on every frame: no hold on its position, and none on its rotation left
    # over from when it was a contact. Nothing is written for contact frames, as there
    # are none.
    assert [(p["property"], p["value"], p["frames"]) for p in sets] == [
        ("keep_global_translation", 0.0, [0, 1, 2, 3, 4, 5]),
        ("keep_global_rotation", 0.0, [0, 1, 2, 3, 4, 5]),
    ]
