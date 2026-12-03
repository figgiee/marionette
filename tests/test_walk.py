"""Offline tests for the one-call walk cycle: the recipe's numbers and the tool's calls."""

from __future__ import annotations

import json

import numpy as np
import pytest

from marionette_mcp import pipeline_tools as pt
from marionette_mcp import rig_tools as rt
from marionette_mcp import walk
from marionette_mcp.posing import Rig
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


def _cascy():
    rest = json.loads((pt.DATA_DIR / "cascy_rest.json").read_text(encoding="utf-8"))
    rig = Rig(rest["points"])
    return rig, lambda pose: {rig.from_rig(k): v for k, v in rig.solve(pose).items()}


def test_the_walk_on_cascy_keeps_the_hand_run_takes_poses():
    # The hand-run take that passed every hard check (2026-12-02): keys at 0/2/4/8/12/18 and
    # their mirrors, feet 13 cm from the midline, ankles 28 cm ahead and behind at the
    # contact. Its ankles sat on the floor's line; now the heel and the ball do, so the
    # front ankle is 0.3 cm up at the strike (it was keyed 2.8 up, the heel hanging in the
    # air) and the back ankle 6.8 up over its ball.
    plan = walk.walk_cycle(walk.CASCY)
    keys = _keys(plan)
    # ... plus the keys that hold the feet on the frames next to each contact: one after
    # it (a slower walk has a frame between the contact and the settle key) and two before.
    assert sorted(keys) == [0, 1, 2, 4, 8, 12, 18, 22, 23, 24, 25, 26, 28, 32, 36, 42, 46, 47, 48]
    z = walk.CASCY.pelvis[2]
    assert keys[0]["pelvis"] == pytest.approx([1.5, 93.27, z], abs=0.02)
    assert keys[0]["foot_l"] == pytest.approx([13.0, 12.03, z + 28], abs=0.02)
    assert keys[0]["foot_r"] == pytest.approx([-13.0, 18.52, z - 28], abs=0.02)
    assert keys[0]["foot_rot_l"] == [0, -30, 0] and keys[0]["toe_r"] == 35
    assert keys[8]["foot_r"] == pytest.approx([-13.0, 32.0, z - 29], abs=0.02)  # the kick
    assert keys[12]["pelvis"][1] == pytest.approx(95.07, abs=0.02)
    assert plan["size"] == {
        "ankles_apart_cm": 61.7,  # the tutorial's, read off its stills: about 62
        "step_cm": 56.0,
        "hip_bob_cm": 2.5,
        "pelvis_lowered_cm": 0.33,  # the front leg now reaches down to a heel on the floor
        "floor_step_cm": 68.8,  # further than the ankles are apart: heel to ball
        "floor_cm_per_frame": 2.87,
    }
    assert all(type(v) is float for v in plan["size"].values())
    assert plan["contacts"] == {
        "foot_MainPoint_l": [[0, 18]],
        "toe_MainPoint_l": [[4, 24]],  # the ball comes down when the foot is flat
        "foot_MainPoint_r": [[24, 42]],
        "toe_MainPoint_r": [[28, 48]],
    }
    assert plan["priority_frames"] == [0, 2, 24, 26, 48]
    assert keys[48] == keys[0]


@pytest.mark.parametrize("frames", [48, 32, 30])
def test_what_is_on_the_floor_rides_it_at_one_speed(frames):
    # Live at 32 frames a cycle: with the ankles on the floor's line the heel skated while
    # the foot rolled flat and the ball skated about 7 cm during the push-off. Now the heel
    # is still on the floor from the strike until the foot is flat, the ball from then
    # until the next contact, the toe tip one key longer; the ankle goes where that puts it.
    rig, solve = _cascy()
    plan = walk.walk_cycle(rig.r0, frames=frames, solve=solve)
    per_frame = plan["size"]["floor_cm_per_frame"]
    assert per_frame == pytest.approx(68.8 / (frames / 2), abs=0.01)
    keys = _keys(plan)
    half = frames // 2
    rest = {
        n: rig.r0[n][1] for n in ("foot_Self0Point_l", "toe_MainPoint_l", "toe_DirectionPoint_l")
    }

    def on_the_floor(point, key_frames):
        seen = [(f, solve(keys[f])[point]) for f in key_frames]
        for f, p in seen:
            assert p[1] == pytest.approx(rest[point], abs=0.05), (point, f, "height")
        ridden = {round(p[2] + per_frame * f, 1) for f, p in seen}
        assert max(ridden) - min(ridden) <= 0.11, (point, sorted(ridden))

    stance = [f for f in sorted(keys) if f <= half]
    flat = [f for f in stance if keys[f]["foot_rot_l"][1] == 0]
    on_the_floor("foot_Self0Point_l", [f for f in stance if f <= flat[-1]])
    on_the_floor("toe_MainPoint_l", [f for f in stance if f >= flat[0]])
    settle = next(p["frame"] for p in plan["poses"] if p["label"] == "settle L")
    on_the_floor("toe_DirectionPoint_l", [*flat, half, half + settle])
    # the ankle itself is not on that line: behind it over the heel, ahead of it over the ball
    ankle = {f: keys[f]["foot_l"][2] + per_frame * f for f in stance}
    assert ankle[flat[0]] - ankle[0] > 4 and ankle[half] - ankle[flat[0]] > 6
    # and the poses at the contact are where they were: ankles half a stride each way
    z = rig.r0["pelvis_MainPoint"][2]
    assert keys[0]["foot_l"][2] == pytest.approx(z + 28, abs=0.1)
    assert keys[0]["foot_r"][2] == pytest.approx(z - 28, abs=0.1)


def _eased_spline(xs, ys):
    """A cubic spline through the keys that starts and ends at rest: what Cascadeur's Bezier
    in-betweens did to take E17 (it gives that take's measured slip to 0.1 cm)."""
    xs, ys = np.asarray(xs, float), np.asarray(ys, float)
    n, h = len(xs), np.diff(xs)
    a, b = np.zeros((n, n)), np.zeros_like(ys)
    for i in range(1, n - 1):
        a[i, i - 1 : i + 2] = h[i - 1], 2 * (h[i - 1] + h[i]), h[i]
        b[i] = 3 * ((ys[i + 1] - ys[i]) / h[i] - (ys[i] - ys[i - 1]) / h[i - 1])
    a[0, :2], b[0] = (2 * h[0], h[0]), 3 * (ys[1] - ys[0]) / h[0]
    a[-1, -2:], b[-1] = (h[-1], 2 * h[-1]), -3 * (ys[-1] - ys[-2]) / h[-1]
    c = np.linalg.solve(a, b.reshape(n, -1)).reshape(b.shape)

    def at(x):
        i = min(max(int(np.searchsorted(xs, x, side="right")) - 1, 0), n - 2)
        t = x - xs[i]
        slope = (ys[i + 1] - ys[i]) / h[i] - h[i] * (2 * c[i] + c[i + 1]) / 3
        return ys[i] + slope * t + c[i] * t * t + (c[i + 1] - c[i]) / (3 * h[i]) * t**3

    return at


def _walk_tracks(rest: str, frames: int, eased: bool, style: str = "heel_strike") -> dict:
    """The walk's keys solved and filled in: straight lines between the keys, or the eased
    spline. Heels, balls and ankles of both feet, frame by frame."""
    points = json.loads((pt.DATA_DIR / f"{rest}_rest.json").read_text(encoding="utf-8"))
    rig = Rig(points.get("points", points))

    def solve(pose):
        return {rig.from_rig(k): v for k, v in rig.solve(pose).items()}

    keys = _keys(walk.walk_cycle(rig.r0, frames=frames, solve=solve, style=style))
    at = sorted(keys)
    fill = {}
    for field, first in keys[0].items():
        ys = [np.atleast_1d(np.asarray(keys[k][field], float)) for k in at]
        if eased:
            fill[field] = _eased_spline(at, ys)
        else:
            fill[field] = lambda f, ys=ys: np.array(
                [np.interp(f, at, [y[j] for y in ys]) for j in range(len(ys[0]))]
            )
    names = [f"{part}_{side}" for side in "lr" for part in ("foot_MainPoint", "foot_Self0Point")]
    names += ["toe_MainPoint_l", "toe_MainPoint_r"]
    tracks = {n: [] for n in names}
    for f in range(frames + 1):
        pose = {
            field: [float(v) for v in fill[field](f)]
            if isinstance(first, list)
            else float(fill[field](f)[0])
            for field, first in keys[0].items()
        }
        got = solve(pose)
        for n in names:
            tracks[n].append(got[n])
    return tracks


def _slip(tracks: dict[str, list], frames: int) -> dict:
    from marionette_mcp import digest as dg

    d = dg.digest_tracks(
        tracks, list(range(frames + 1)), 30.0, contact_points=list(tracks), in_place=True
    )
    assert "airborne" not in d["per_frame_support"]
    return d["in_place"]


@pytest.mark.parametrize(("rest", "frames"), [("cascy", 32), ("cascy", 48), ("ue5_quinn", 32)])
def test_the_walk_passes_the_slip_check_it_will_be_scored_by(rest, frames):
    # The keys solved, in-betweens taken as straight lines between them, and read by the
    # digest the benchmark's sliding check uses. This guards the keys.
    points = json.loads((pt.DATA_DIR / f"{rest}_rest.json").read_text(encoding="utf-8"))
    rig = Rig(points.get("points", points))
    found = _slip(_walk_tracks(rest, frames, eased=False), frames)
    assert found["cm_per_frame"][1] == pytest.approx(-2 * d_step(rig, frames), abs=0.02)
    assert found["worst_slip"]["cm"] < 0.5


@pytest.mark.parametrize(
    ("rest", "frames"), [("cascy", 32), ("cascy", 48), ("cascy", 30), ("ue5_quinn", 32)]
)
def test_the_feet_stay_on_the_floor_through_in_betweens_that_ease_at_the_clips_ends(rest, frames):
    # Cascadeur's Bezier in-betweens bring everything to rest at the clip's first and last
    # key. The keys next to each contact leave them no frame to do it on.
    assert _slip(_walk_tracks(rest, frames, eased=True), frames)["worst_slip"]["cm"] < 0.8


def test_without_the_keys_before_the_contact_the_last_push_off_slips(monkeypatch):
    # Take E17, live: last keys at 28 and 32, the right ball 1.5 to 2.7 cm behind the floor
    # on frames 29 to 31 and 3.68 cm of slip in the digest; the left ball, mid-clip, 0.45.
    monkeypatch.setattr(walk, "LEAD_IN", ())
    worst = _slip(_walk_tracks("cascy", 32, eased=True), 32)["worst_slip"]
    assert worst["point"] == "toe_MainPoint_r" and worst["span"][1] == 31
    assert worst["cm"] == pytest.approx(3.7, abs=0.3)


def d_step(rig, frames):
    return walk.walk_cycle(rig.r0, frames=frames)["size"]["floor_step_cm"] / frames


def test_a_rig_without_heel_points_still_gets_a_foot():
    rig, _ = _cascy()
    bare = {k: v for k, v in rig.r0.items() if "Self0Point" not in k and "Direction" not in k}
    d = walk.dims(bare)
    assert d.ball == pytest.approx(walk.CASCY.ball, abs=0.01)
    assert d.heel[1] < 0 and d.heel[0] == d.ball[0]
    assert walk.walk_cycle(bare)["size"]["floor_step_cm"] > 60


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
    # the arms drag behind the legs: at the contact they are still swinging out (40 cm apart
    # along the walk) and reach the ends of their swing four frames later (55 cm apart)
    assert contact["hand_MainPoint_r"][2] > contact["hand_MainPoint_l"][2] + 40
    later = solve(_keys(plan)[min(f for f in _keys(plan) if f >= 4)])
    assert later["hand_MainPoint_r"][2] > later["hand_MainPoint_l"][2] + 50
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
    assert len(at) == 38
    # frame 0: the right hand is in front, the left behind; half a cycle later they swap
    assert at[(0, "r")]["middle"] == [24.9, 29.9, 18.5]  # still closing: it peaks at frame 4
    assert at[(0, "l")]["middle"] == [15.1, 20.1, 11.5]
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
    assert len(fingers) == 1 and len(fingers[0]["keys"]) == 19
    assert len(fingers[0]["keys"]["0"]) == 30 and len(fingers[0]["base_quaternions"]) == 30
    assert out["fingers"]["measured_from"] == "ue5_quinn"
    # contacts under the rig's names, then the priority frames on the centre of mass
    spans = next(p for c, p in rec.calls if c == "fulcrum_spans_set")["spans"]
    assert spans["ball_MainPoint_l"] == [[4, 24]] and spans["foot_MainPoint_r"] == [[24, 42]]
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
    assert sorted(out["key_frames"]) == [
        *(0, 1, 2, 4, 6, 9, 10, 11),
        *(12, 13, 14, 16, 18, 21, 22, 23, 24),
    ]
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
    assert "f_index1_Box_r" in keys and keys["f_middle2_Box_r"][2] == 29.9
    assert out["fingers"]["measured_from"] == "cascy"


def test_block_walk_cycle_defaults_to_the_tutorials_pace(monkeypatch):
    # The tutorial's cycle is 32 frames at 30 fps (its editor selects 32-64 as one cycle);
    # the recipe was first made at 48, which is 1.5 times slower.
    rec = Recorder(_tool_replies(UNREAL_HAND))
    monkeypatch.setattr(pt, "_call", rec)
    out = rt.block_walk_cycle(rest_file="ue5_quinn")
    assert out["frames"] == [0, walk.TUTORIAL_FRAMES] == [0, 32]
    assert sorted(out["key_frames"]) == [
        *(0, 1, 3, 5, 8, 12, 14, 15),
        *(16, 17, 19, 21, 24, 28, 30, 31, 32),
    ]
    assert rec.calls[0][1]["frames"] == 33
    spans = next(p for c, p in rec.calls if c == "fulcrum_spans_set")["spans"]
    assert spans["ball_MainPoint_l"] == [[3, 16]] and spans["foot_MainPoint_r"] == [[16, 28]]
    priority = [
        p for c, p in rec.calls if c == "behaviour_set" and p["property"] == "priority_frame"
    ]
    assert priority[0]["frames"] == [0, 1, 16, 17, 32]
    assert out["next_call"]["arguments"]["frame_end"] == 32
    # The same walk, only faster: the same size, the floor covering a step in fewer frames.
    slow = walk.walk_cycle(walk.CASCY, frames=48)["size"]
    fast = walk.walk_cycle(walk.CASCY, frames=32)["size"]
    assert fast.pop("floor_cm_per_frame") == 4.3 and slow.pop("floor_cm_per_frame") == 2.87
    assert fast == slow


def _scene_at_frame_0(points: dict, monkeypatch) -> dict:
    """Replies for a scene whose frame 0 shows ``points`` (rig_rest_dump's format)."""
    monkeypatch.setattr(pt, "_rig_cache", {})
    monkeypatch.setattr(pt, "_target_scene", None, raising=False)
    replies = _tool_replies(CASCY_HAND)
    replies["scene_info"] = {"scene_name": "walk-test"}
    replies["rig_rest_dump"] = {"points": points}
    return replies


def test_a_second_walk_on_an_animated_cascy_is_sized_from_cascys_rest(monkeypatch):
    # Frame 0 of a scene that already has the walk is its contact pose: the ankles 56 cm
    # apart along the floor. Bone lengths don't change with the pose, so the rig is known.
    shipped = json.loads((pt.DATA_DIR / "cascy_rest.json").read_text(encoding="utf-8"))
    shipped = shipped.get("points", shipped)
    rig, solve = _cascy()
    walked = solve(_keys(walk.walk_cycle(rig.r0, frames=32, solve=solve))[0])
    points = {
        name: [kind, *walked.get(rig.from_rig(name), xyz)] for name, (kind, *xyz) in shipped.items()
    }
    rec = Recorder(_scene_at_frame_0(points, monkeypatch))
    monkeypatch.setattr(pt, "_call", rec)
    out = rt.block_walk_cycle(contacts=False, fingers=False)
    assert out["rest_source"] == "file:cascy (the open rig's bones match it)"
    assert out["size"]["ankles_apart_cm"] == 61.7


def test_a_walk_is_not_sized_from_a_rig_that_is_not_standing(monkeypatch):
    shipped = json.loads((pt.DATA_DIR / "ue5_quinn_rest.json").read_text(encoding="utf-8"))
    shipped = shipped.get("points", shipped)
    # Another character (every length 10 % longer), its right foot 20 cm ahead at frame 0.
    points = {name: [kind, *(1.1 * v for v in xyz)] for name, (kind, *xyz) in shipped.items()}
    standing = Recorder(_scene_at_frame_0(points, monkeypatch))
    monkeypatch.setattr(pt, "_call", standing)
    assert rt.block_walk_cycle(contacts=False, fingers=False)["rest_source"].startswith("frame 0")
    foot = next(n for n in points if n.startswith("foot_MainPoint_r"))
    points[foot] = [points[foot][0], points[foot][1], points[foot][2], points[foot][3] + 20.0]
    stepping = Recorder(_scene_at_frame_0(points, monkeypatch))
    monkeypatch.setattr(pt, "_call", stepping)
    with pytest.raises(ValueError, match="not a rest pose.*rest_file"):
        rt.block_walk_cycle(contacts=False, fingers=False)


def test_block_walk_cycle_says_when_a_contact_has_no_fulcrum(monkeypatch):
    replies = _tool_replies(UNREAL_HAND)
    replies["fulcrum_spans_set"] = {"frames": 33, "no_fulcrum_behaviour": ["ball_MainPoint_r"]}
    monkeypatch.setattr(pt, "_call", Recorder(replies))
    out = rt.block_walk_cycle(rest_file="ue5_quinn", fingers=False)
    assert "ball_MainPoint_r has no FulcrumPoint behaviour" in out["warnings"][0]


@pytest.mark.parametrize("frames", [32, 48])
def test_the_tutorials_timing_lands_flat_and_keeps_the_back_foot_down(frames):
    # Measured on every frame of the tutorial's video: the foot lands toes low and is flat at
    # once, the back heel stays down until three frames after the other foot lands (of a
    # 32-frame cycle) and the toe leaves about five frames after that.
    rig, solve = _cascy()
    plan = walk.walk_cycle(rig.r0, frames=frames, solve=solve, style="tutorial")
    keys = _keys(plan)
    contact = keys[0]
    assert contact["foot_rot_l"] == [0, 0, 0] and contact["foot_rot_r"] == [0, 0, 0]
    heel = rig.r0["foot_Self0Point_r"][1]
    settle = solve(keys[min(f for f in keys if f > 0)])
    assert settle["foot_Self0Point_r"][1] == pytest.approx(heel, abs=0.05)  # back heel down
    # the spans run past the loop's end and go on from frame 0
    half = frames // 2
    assert plan["contacts"]["foot_MainPoint_l"] == [[0, round(27 * frames / 48)]]
    assert plan["contacts"]["toe_MainPoint_r"] == [
        [0, round(30 * frames / 48) - half],
        [half, frames],
    ]
    tracks = _walk_tracks("cascy", frames, eased=True, style="tutorial")
    found = _slip(tracks, frames)
    assert found["worst_slip"]["cm"] < 0.8
    with pytest.raises(ValueError, match="style"):
        walk.walk_cycle(rig.r0, frames=frames, style="moonwalk")


@pytest.mark.parametrize("style", ["heel_strike", "tutorial"])
@pytest.mark.parametrize("frames", [24, 32, 48, 64])
def test_the_contact_spans_pass_lint_take(style, frames):
    # Live E20 (2026-12-02): lint_take() on the tutorial style flagged the ball 7 cm off its
    # glide, because its span ran on while the foot stood on its toe tip. The same keys,
    # eased as Cascadeur does, read by the lint with the spans the tool sets.
    from marionette_mcp import motion_checks as mc

    rig, solve = _cascy()
    plan = walk.walk_cycle(rig.r0, frames=frames, solve=solve, style=style)
    tracks = _walk_tracks("cascy", frames, eased=True, style=style)
    contacts = plan["contacts"]
    problems = mc.lint_tracks(
        tracks,
        list(range(frames + 1)),
        contacts,
        "pelvis_MainPoint",
        1.0889,
        in_place=True,
        measured_at=mc.heel_stand_ins(contacts, set(tracks)),
    )
    assert not [p for p in problems if "why" in p]
    assert mc.looks_in_place(tracks, list(range(frames + 1)), contacts, "pelvis_MainPoint")
