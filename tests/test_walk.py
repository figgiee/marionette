"""Offline tests for the one-call walk cycle: the recipe's numbers and the tool's calls."""

from __future__ import annotations

import json

import numpy as np
import pytest

from poppet_mcp import pipeline_tools as pt
from poppet_mcp import rig_tools as rt
from poppet_mcp import walk
from poppet_mcp.posing import Rig
from tests.test_rig_tools import CASCY_HAND, UNREAL_HAND, Recorder, _rig


def _quinn():
    rest = json.loads((pt.DATA_DIR / "ue5_quinn_rest.json").read_text(encoding="utf-8"))
    rig = Rig(rest.get("points", rest))
    return rig, lambda pose: {rig.from_rig(k): v for k, v in rig.solve(pose).items()}


def _keys(plan):
    return {p["frame"]: p["pose"] for p in plan["poses"]}


def test_cascys_numbers_are_its_shipped_rest_pose():
    rest = json.loads((pt.DATA_DIR / "cascy_rest.json").read_text(encoding="utf-8"))
    got = walk.dims(Rig(rest["points"]).r0)
    for field, want in walk.CASCY.__dict__.items():
        assert getattr(got, field) == pytest.approx(want, abs=0.06), field


def test_the_walk_on_cascy_is_the_hand_run_take():
    # The numbers of the hand-run take that passed every hard check with 0 cm of slip
    # (2026-12-02): keys at 0/2/4/8/12/18 and their mirrors, feet 13 cm from the midline,
    # 28 cm ahead and behind, ankle 14.5 at the heel strike, pelvis 93.6 at the contact.
    plan = walk.walk_cycle(walk.CASCY)
    keys = _keys(plan)
    assert sorted(keys) == [0, 2, 4, 8, 12, 18, 24, 26, 28, 32, 36, 42, 48]
    z = walk.CASCY.pelvis[2]
    assert keys[0]["pelvis"] == pytest.approx([1.5, 93.6, z], abs=0.02)
    assert keys[0]["foot_l"] == pytest.approx([13.0, 14.5, z + 28], abs=0.02)
    assert keys[0]["foot_r"] == pytest.approx([-13.0, 17.0, z - 28], abs=0.02)
    assert keys[0]["foot_rot_l"] == [0, -30, 0] and keys[0]["toe_r"] == 35
    assert keys[8]["foot_r"] == pytest.approx([-13.0, 32.0, z - 29], abs=0.02)  # the kick
    assert keys[12]["pelvis"][1] == pytest.approx(95.4, abs=0.02)
    assert plan["size"] == {
        "ankles_apart_cm": 61.7,  # the tutorial's, read off its stills: about 62
        "step_cm": 56.0,
        "hip_bob_cm": 2.5,
        "pelvis_lowered_cm": 0.0,
    }
    assert plan["contacts"] == {
        "foot_MainPoint_l": [[0, 18]],
        "toe_MainPoint_l": [[0, 24]],
        "foot_MainPoint_r": [[24, 42]],
        "toe_MainPoint_r": [[24, 48]],
    }
    assert plan["priority_frames"] == [0, 2, 24, 26, 48]
    assert keys[48] == keys[0]


def test_the_planted_foot_glides_at_one_speed():
    keys = _keys(walk.walk_cycle(walk.CASCY))
    stance = [(f, keys[f]["foot_l"][2]) for f in (0, 2, 4, 8, 12, 18)]
    speeds = [(z1 - z0) / (f1 - f0) for (f0, z0), (f1, z1) in zip(stance, stance[1:])]
    # half a stride every 12 frames, on every section
    assert speeds == pytest.approx([-28 / 12] * 5, abs=0.006)
    # ... also on a cycle whose keys don't land on the recipe's own frames
    short = _keys(walk.walk_cycle(walk.CASCY, frames=30))
    frames = [f for f in sorted(short) if f < 15]
    assert frames == [0, 1, 2, 5, 8, 11]
    speeds = [
        (short[b]["foot_l"][2] - short[a]["foot_l"][2]) / (b - a)
        for a, b in zip(frames, frames[1:])
    ]
    assert speeds == pytest.approx([-28 / 7.5] * 5, abs=0.011)


def test_the_second_step_mirrors_the_first():
    keys = _keys(walk.walk_cycle(walk.CASCY))
    a, b = keys[4], keys[28]
    assert b["pelvis"] == [-a["pelvis"][0], a["pelvis"][1], a["pelvis"][2]]
    assert b["foot_r"] == [-a["foot_l"][0], *a["foot_l"][1:]]
    assert b["hand_l"] == [-a["hand_r"][0], *a["hand_r"][1:]]
    assert b["pelvis_rot"] == [-a["pelvis_rot"][0], 0, -a["pelvis_rot"][2]]
    assert b["chest_rot"][0] == -a["chest_rot"][0] and b["chest_rot"][2] == -a["chest_rot"][2]
    assert b["elbow_l"][0] == -a["elbow_r"][0] and b["toe_r"] == a["toe_l"]
    # a rig that does not stand on x = 0 is mirrored about its own middle
    off = walk.Dims(**{**walk.CASCY.__dict__, "pelvis": (40.0, 95.63, -5.2)})
    moved = _keys(walk.walk_cycle(off))
    assert moved[4]["foot_l"][0] == pytest.approx(53.0) and moved[28]["foot_r"][0] == 27.0
    assert moved[4]["pelvis"][0] + moved[28]["pelvis"][0] == pytest.approx(80.0)


def test_the_leading_hip_and_the_leading_shoulder_go_forward():
    # Live, E7 to E13: with the left foot in front the pelvis was turned left (right hip
    # forward) and the chest right (right shoulder back while the right arm swung forward).
    # Every take scored 2 of 5 for overlap with "rigid upper body, hands hovering".
    rig, solve = _quinn()
    plan = walk.walk_cycle(rig.r0, solve=solve)
    contact = solve(_keys(plan)[0])  # left foot in front, right hand in front
    assert contact["foot_MainPoint_l"][2] > contact["foot_MainPoint_r"][2] + 50
    assert contact["hand_MainPoint_r"][2] > contact["hand_MainPoint_l"][2] + 50
    assert contact["thigh_MainPoint_l"][2] > contact["thigh_MainPoint_r"][2] + 1.5
    assert contact["arm_MainPoint_r"][2] > contact["arm_MainPoint_l"][2] + 4
    # the head still faces where the walk goes: the neck and head undo the turn below them
    pose = _keys(plan)[0]
    below = pose["pelvis_rot"][0] + pose["stomach_rot"][0] + pose["chest_rot"][0]
    assert below == 10 and pose["neck_rot"][0] + pose["head_rot"][0] == -below


def test_every_key_is_in_reach_on_another_rig():
    rig, solve = _quinn()
    plan = walk.walk_cycle(rig.r0, solve=solve)
    back_swing = []
    for item in plan["poses"]:
        pose, got = item["pose"], solve(item["pose"])
        for side in "lr":
            foot = np.array(got["foot_MainPoint_" + side]) - np.array(pose["foot_" + side])
            hand = np.array(got["hand_MainPoint_" + side]) - np.array(pose["hand_" + side])
            assert np.linalg.norm(foot) < 0.05, (item["frame"], side, "foot")
            assert np.linalg.norm(hand) < 0.5, (item["frame"], side, "hand")
            back_swing.append(got["hand_MainPoint_" + side][2] - got["pelvis_MainPoint"][2])
        assert (
            min(got["foot_MainPoint_l"][1], got["foot_MainPoint_r"][1]) >= rig.ankle_height - 0.01
        )
    # the back swing ends well behind the hip (a hand parked at the hip lost 2 points)
    assert min(back_swing) < -22
    # sized by the leg: Quinn's is a little longer than Cascy's
    assert plan["size"]["step_cm"] == pytest.approx(56.0 * walk.dims(rig.r0).leg / 83.9, abs=0.1)


def test_a_leg_is_never_asked_to_reach_past_its_length():
    stubby = walk.Dims(**{**walk.CASCY.__dict__, "leg_full": 82.0})
    plan = walk.walk_cycle(stubby)
    assert plan["size"]["pelvis_lowered_cm"] > 1.0
    assert _keys(plan)[0]["pelvis"][1] < 93.0
    assert plan["size"]["hip_bob_cm"] == 2.5  # the whole walk drops; its shape stays


def test_fingers_close_as_the_hand_comes_forward():
    plan = walk.walk_cycle(walk.CASCY)
    at = {(f["frame"], f["side"]): f["per_finger"] for f in plan["fingers"]}
    assert len(at) == 26
    # frame 0: the right hand is in front, the left behind; half a cycle later they swap
    assert at[(0, "r")]["middle"] == [26.9, 31.9, 20.0]
    assert at[(0, "l")]["middle"] == [13.1, 18.1, 10.0]
    assert at[(24, "l")] == at[(0, "r")] and at[(48, "r")] == at[(0, "r")]
    assert at[(0, "r")]["thumb"] == [12.0, 8.0, 5.0]


def test_walk_cycle_rejects_what_it_cannot_key():
    with pytest.raises(ValueError, match="even"):
        walk.walk_cycle(walk.CASCY, frames=47)
    with pytest.raises(ValueError, match="at least 24"):
        walk.walk_cycle(walk.CASCY, frames=16)
    with pytest.raises(ValueError, match="stride"):
        walk.walk_cycle(walk.CASCY, stride=3)


def _tool_replies(hand):
    return {
        "pose_keys_set": {"keyed_frames": 13},
        "objects_list": _rig(hand + ["foot_MainPoint_l", "ball_MainPoint_l"]),
        "local_rotation_keys_set": {"frames": 13, "values": 390},
        "fulcrum_spans_set": {"frames": 49, "readback": {}, "no_fulcrum_behaviour": []},
        "scene_timing": {"frames": 49},
        "behaviours_get": lambda p: {"objects": {p["object_names"][0]: {}}},
        "behaviour_set": {"written": {}, "readback": {}},
    }


def test_block_walk_cycle_does_the_whole_setup_in_order(monkeypatch):
    rec = Recorder(_tool_replies(UNREAL_HAND))
    monkeypatch.setattr(pt, "_call", rec)
    out = rt.block_walk_cycle(rest_file="ue5_quinn", frames=48)
    order = [c for c, _ in rec.calls]
    assert order[0] == "pose_keys_set"
    assert order.index("local_rotation_keys_set") < order.index("fulcrum_spans_set")
    keyed = rec.calls[0][1]
    assert sorted(int(f) for f in keyed["keys"]) == sorted(out["key_frames"])
    assert keyed["reset"] is True and keyed["frames"] == 49 and keyed["interpolation"] == "BEZIER"
    assert "upperarm_MainPoint_l" in keyed["keys"]["0"]  # the rig's own (Unreal) names
    # both hands on every key, in one call, measured from the shipped open hand
    fingers = [p for c, p in rec.calls if c == "local_rotation_keys_set"]
    assert len(fingers) == 1 and len(fingers[0]["keys"]) == 13
    assert len(fingers[0]["keys"]["0"]) == 30 and len(fingers[0]["base_quaternions"]) == 30
    assert out["fingers"]["measured_from"] == "ue5_quinn"
    # contacts under the rig's names, then the priority frames on the centre of mass
    spans = next(p for c, p in rec.calls if c == "fulcrum_spans_set")["spans"]
    assert spans["ball_MainPoint_l"] == [[0, 24]] and spans["foot_MainPoint_r"] == [[24, 42]]
    priority = [
        p for c, p in rec.calls if c == "behaviour_set" and p["property"] == "priority_frame"
    ]
    assert priority and priority[0]["frames"] == [0, 2, 24, 26, 48]
    assert out["key_frames"][0] == "contact L" and out["key_frames"][26] == "settle R"
    assert out["size"]["ankles_apart_cm"] > 60 and "next_call" in out["next"]
    # Live: the first hint read physics_pass(steps=[...]) and failed as written, because
    # objects and the frame range are required. The reply carries the whole call.
    call = out["next_call"]
    assert call["tool"] == "physics_pass" and call["arguments"]["frame_end"] == 48
    assert "foot_MainPoint_l" in call["arguments"]["objects"]
    import inspect

    assert set(call["arguments"]) <= set(inspect.signature(pt.physics_pass).parameters)
    assert out["rest_source"] == "file:ue5_quinn"


def test_block_walk_cycle_keeps_going_on_a_rig_without_finger_controllers(monkeypatch):
    replies = _tool_replies([])
    rec = Recorder(replies)
    monkeypatch.setattr(pt, "_call", rec)
    out = rt.block_walk_cycle(rest_file="ue5_quinn", frames=24, contacts=False)
    assert "no finger controller" in out["fingers"]["skipped"]
    assert sorted(out["key_frames"]) == [0, 1, 2, 4, 6, 9, 12, 13, 14, 16, 18, 21, 24]
    assert not [c for c, _ in rec.calls if c in ("fulcrum_spans_set", "behaviour_set")]
    assert (
        out["next"].startswith("setup_contacts")
        and out["next_call"]["arguments"]["frame_end"] == 24
    )


def test_block_walk_cycle_reads_cascys_fingers(monkeypatch):
    rec = Recorder(_tool_replies(CASCY_HAND))
    monkeypatch.setattr(pt, "_call", rec)
    out = rt.block_walk_cycle(rest_file="ue5_quinn", contacts=False)
    keys = next(p for c, p in rec.calls if c == "local_rotation_keys_set")["keys"]["0"]
    assert "f_index1_Box_r" in keys and keys["f_middle2_Box_r"][2] == 31.9
    assert out["fingers"]["measured_from"] == "cascy"


def test_block_walk_cycle_defaults_to_the_tutorials_pace(monkeypatch):
    # The tutorial's cycle is 32 frames at 30 fps (its editor selects 32-64 as one cycle);
    # the recipe was first made at 48, which is 1.5 times slower.
    rec = Recorder(_tool_replies(UNREAL_HAND))
    monkeypatch.setattr(pt, "_call", rec)
    out = rt.block_walk_cycle(rest_file="ue5_quinn")
    assert out["frames"] == [0, walk.TUTORIAL_FRAMES] == [0, 32]
    assert sorted(out["key_frames"]) == [0, 1, 3, 5, 8, 12, 16, 17, 19, 21, 24, 28, 32]
    assert rec.calls[0][1]["frames"] == 33
    spans = next(p for c, p in rec.calls if c == "fulcrum_spans_set")["spans"]
    assert spans["ball_MainPoint_l"] == [[0, 16]] and spans["foot_MainPoint_r"] == [[16, 28]]
    priority = [
        p for c, p in rec.calls if c == "behaviour_set" and p["property"] == "priority_frame"
    ]
    assert priority[0]["frames"] == [0, 1, 16, 17, 32]
    assert out["next_call"]["arguments"]["frame_end"] == 32
    # The same walk, only faster: the same size and the same steady glide of the planted foot.
    slow = walk.walk_cycle(walk.CASCY, frames=48)
    fast = walk.walk_cycle(walk.CASCY, frames=32)
    assert fast["size"] == slow["size"]
    planted = {p["frame"]: p["pose"]["foot_l"][2] for p in fast["poses"] if p["frame"] <= 12}
    per_frame = [(planted[0] - planted[f]) / f for f in sorted(planted) if f]
    assert max(per_frame) - min(per_frame) < 0.02
