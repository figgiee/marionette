"""Offline tests for the animation pipeline tools and the pose solver."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from marionette_mcp import pipeline_tools as pt
from marionette_mcp.posing import Rig, detect_naming

FIXTURE = Path(__file__).with_name("fixtures_quinn_rest.json")


@pytest.fixture
def quinn_rest():
    return json.loads(FIXTURE.read_text())


class FakeCascadeur:
    """Records commands and answers the few the pipeline tools read."""

    def __init__(self, rest):
        self.rest = rest
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, command, **params):
        self.calls.append((command, params))
        if command == "rig_rest_dump":
            types = params.get("types") or ["Point", "Limb Direction", "Joint"]
            pts = {k: v for k, v in self.rest.items() if v[0] in types}
            return {"frame": 0, "count": len(pts), "points": pts, "errors": {}}
        if command == "scene_info":
            return {"name": "Quinn"}
        if command == "pose_keys_set":
            keys = params["keys"]
            return {"frames": len(keys), "values": sum(len(v) for v in keys.values())}
        if command == "rig_audit":
            joints = {k for k, v in self.rest.items() if v[0] == "Joint"}
            return {
                "missing_joints": sorted(set(params["expected_joints"]) - joints),
                "extra_joints": [],
                "contact_point_behaviours": {
                    n: {"FulcrumPoint": True, "Transform": True} for n in params["contact_points"]
                },
            }
        if command == "motion_sample":
            frames = range(params["frame_start"], params["frame_end"] + 1, params["frame_step"])
            return {
                "frames": [
                    {
                        "frame": f,
                        "objects": {
                            n: {"position": [0.0, 90.0, float(f)]} for n in params["object_names"]
                        },
                    }
                    for f in frames
                ]
            }
        if command == "glb_import":
            return {"imported": [{"name": "Box", "type": "Mesh"}]}
        return {"ok": True}


@pytest.fixture
def fake(monkeypatch, quinn_rest):
    f = FakeCascadeur(quinn_rest)
    monkeypatch.setattr(pt, "_call", f)
    pt._rig_cache.clear()
    return f


def test_solver_reproduces_rest_pose(quinn_rest):
    rig = Rig(quinn_rest)
    assert rig.naming == "ue" == detect_naming(quinn_rest)
    solved = rig.solve(rig.rest_pose())
    errors = {
        n: np.linalg.norm(np.array(p) - np.array(quinn_rest[n][1:])) for n, p in solved.items()
    }
    assert max(errors.values()) < 0.5, {n: e for n, e in errors.items() if e >= 0.5}
    assert "lowerarm_MainPoint_l" in solved and "forearm_MainPoint_l" not in solved


def test_solver_keeps_bone_lengths(quinn_rest):
    rig = Rig(quinn_rest)
    pose = rig.rest_pose()
    pose.update(pelvis=[0, 80, 20], foot_l=[10, rig.ankle_height, 60], hand_r=[-30, 120, 40])
    out = rig.solve(pose)
    for a, b in (
        ("thigh_MainPoint_l", "calf_MainPoint_l"),
        ("calf_MainPoint_l", "foot_MainPoint_l"),
        ("upperarm_MainPoint_r", "lowerarm_MainPoint_r"),
    ):
        rest_len = np.linalg.norm(np.array(quinn_rest[a][1:]) - np.array(quinn_rest[b][1:]))
        assert abs(np.linalg.norm(np.array(out[a]) - np.array(out[b])) - rest_len) < 0.05


def test_rig_rejects_missing_points(quinn_rest):
    partial = {k: v for k, v in quinn_rest.items() if not k.startswith("calf_")}
    with pytest.raises(ValueError, match="calf_MainPoint"):
        Rig(partial)


def test_block_poses_keys_every_solved_point(fake):
    rig = Rig(fake.rest)
    result = pt.block_poses(
        [{"frame": 4, "label": "plant", "pose": rig.rest_pose()}], reset_frames=40
    )
    command, params = [c for c in fake.calls if c[0] == "pose_keys_set"][0]
    assert params["reset"] is True and params["frames"] == 40
    assert set(params["keys"]) == {"4"}
    assert result["labels"] == {4: "plant"} and result["naming"] == "ue"


def test_rig_audit_uses_shipped_quinn_reference(fake):
    result = pt.rig_audit()
    _, params = [c for c in fake.calls if c[0] == "rig_audit"][0]
    assert "ball_MainPoint_l" in params["contact_points"]
    assert len(params["expected_joints"]) == 89
    assert result["passed"] is True


def test_rig_audit_fails_without_fulcrum(fake, monkeypatch):
    original = fake.__call__

    def no_fulcrum(command, **params):
        out = original(command, **params)
        if command == "rig_audit":
            out["contact_point_behaviours"]["hand_MainPoint_l"] = {"FulcrumPoint": False}
        return out

    monkeypatch.setattr(pt, "_call", no_fulcrum)
    result = pt.rig_audit()
    assert result["passed"] is False
    assert result["contact_points_without_fulcrum"] == ["hand_MainPoint_l"]


def test_unknown_joint_reference(fake):
    with pytest.raises(ValueError, match="ue5_quinn"):
        pt.rig_audit(expected_joints="nope")


def test_add_box_obstacle_writes_glb_and_requests_collision(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    result = pt.add_box_obstacle([-80, 0, 0], [80, 88, 45], name="Vault Box")
    glb = Path(result["glb"])
    assert glb.read_bytes()[:4] == b"glTF"
    assert ("call_action", {"action_id": "Collision.Add kinematic mesh"}) in fake.calls
    assert ("selection_set", {"object_names": ["Box"]}) in fake.calls


def test_physics_pass_answers_snap_dialog_and_reads_log(fake, monkeypatch, tmp_path):
    log = tmp_path / "cascadeur_log.log"
    log.write_text("old line\n")
    monkeypatch.setattr(pt, "CASCADEUR_LOG", log)
    original = fake.__call__
    written = {
        "AutoPhysicsTool.Switch Auto Physics": "Autophysics core finished\n",
        "AutoPhysicsTool.Snap to Auto Physics": "Command: Snap to autophysics\n",
        "View.FixCollisions": "Collision cleaning completed from 0 to 4 frames\n",
    }

    def cascadeur(command, **params):
        if command == "call_action":
            with log.open("a") as f:
                f.write(written.get(params["action_id"], ""))
        if command == "dialog_answer":
            fake.calls.append((command, params))
            return {"pressed": 1}
        if command == "dialogs_list":
            return {"dialogs": []}
        if command == "keys_report":
            return {"key_frames": [0, 4]}
        if command == "scene_timing":
            return {"frames": 5}
        return original(command, **params)

    monkeypatch.setattr(pt, "_call", cascadeur)
    result = pt.physics_pass(
        ["pelvis_MainPoint"],
        0,
        4,
        steps=["autophysics_on", "autophysics_snap", "collision_cleaning"],
        apply_to="only_keys",
        timeout_sec=5,
    )
    on, snap, clean = result["steps"]
    assert on["solver_finished"] is True
    assert snap["dialog_answered"] == "Only keys" and snap["ran"] is True
    assert clean["action"] == "View.FixCollisions" and clean["ran"] is True
    assert result["counts_as_physics_pass"] is True
    assert result["changed"] is False and result["open_dialogs"] == []


def test_physics_pass_reports_an_action_cascadeur_does_not_know(fake, monkeypatch, tmp_path):
    log = tmp_path / "cascadeur_log.log"
    log.write_text("")
    monkeypatch.setattr(pt, "CASCADEUR_LOG", log)
    original = fake.__call__

    def cascadeur(command, **params):
        if command == "call_action":
            with log.open("a") as f:
                f.write("ERROR Action manager does not contain id: " + params["action_id"] + "\n")
        if command == "dialog_answer":
            return {"pressed": 1}
        if command == "dialogs_list":
            return {"dialogs": []}
        if command == "keys_report":
            return {"key_frames": [0, 4]}
        return original(command, **params)

    monkeypatch.setattr(pt, "_call", cascadeur)
    result = pt.physics_pass(["pelvis_MainPoint"], 0, 4, timeout_sec=2)
    assert result["counts_as_physics_pass"] is False
    assert set(result["steps_not_run"]) == {
        "autophysics_on",
        "autophysics_snap",
        "collision_cleaning",
    }
    # An unknown toggle is not toggled a second time.
    switches = [
        c for c in fake.calls if c[0] == "call_action" and "Switch" in c[1].get("action_id", "")
    ]
    assert len(switches) <= 1


def test_physics_pass_rejects_unknown_step(fake):
    with pytest.raises(ValueError, match="autophysics_snap"):
        pt.physics_pass(["pelvis_MainPoint"], 0, 4, steps=["magic"])


def test_camera_presets():
    cam = pt._camera_for("side_left", [0, 90, 100], None)
    assert cam["position"][0] == 520.0 and cam["position"][2] == 100
    with pytest.raises(ValueError):
        pt._camera_for("orbit", [0, 0, 0], None)


def test_contact_sheet(tmp_path):
    from PIL import Image

    paths = []
    for i in range(5):
        p = tmp_path / f"{i}.png"
        Image.new("RGB", (160, 90), (i * 40, 0, 0)).save(p)
        paths.append(str(p))
    result = pt.make_contact_sheet(
        paths, str(tmp_path / "sheet.png"), cols=3, labels=["a", "b", "c", "d", "e"], cell_width=160
    )
    sheet = Image.open(result["path"])
    assert sheet.size == (480, 180)


class _PreflightConn:
    url = "http://127.0.0.1:8766"

    def health(self):
        return {"ok": True}

    def request(self, command, params):
        return {"pong": True, "has_scene": True}


def test_preflight_is_ready_signed_out_and_warns(monkeypatch, tmp_path):
    log = tmp_path / "cascadeur_log.log"
    log.write_text(
        "2026-12-02 Program version: 2026.2.3 abc\nok\n[auth] invalid or expired JSON Web Token\n"
    )
    monkeypatch.setattr(pt, "CASCADEUR_LOG", log)
    monkeypatch.setattr(pt, "_connection", lambda: _PreflightConn())
    report = pt.cascadeur_preflight()
    assert report["ready"] is True and report["problems"] == []
    assert report["signed_in"] is False
    assert any("unbake_take" in w for w in report["warnings"])
    assert report["cascadeur_version"] == "2026.2.3"


def test_preflight_ignores_login_errors_from_an_earlier_launch(monkeypatch, tmp_path):
    log = tmp_path / "cascadeur_log.log"
    log.write_text(
        "Program version: 2026.2.2 old\n[auth] invalid or expired JSON Web Token\n"
        "Program version: 2026.2.3 new\nok\n"
    )
    monkeypatch.setattr(pt, "CASCADEUR_LOG", log)
    monkeypatch.setattr(pt, "_connection", lambda: _PreflightConn())
    report = pt.cascadeur_preflight()
    assert report["warnings"] == []
    assert report["cascadeur_version"] == "2026.2.3"


def test_run_script_refuses_video_export(monkeypatch):
    from marionette_mcp import server

    with pytest.raises(ValueError, match="render_frames"):
        server.run_script("r.play_to_video_file(sv, p, 'x.mp4')")


def test_inapp_exec_refuses_video_export():
    from tests.runtime_loader import runtime

    reply = runtime._dispatch_legacy(
        {"type": "exec_csc", "params": {"code": "x.play_to_video_file()"}}, None
    )
    assert reply["status"] == "error" and "render_frames" in reply["message"]


def test_inapp_frames_to_spans():
    from tests.runtime_loader import runtime

    assert runtime._frames_to_spans([1, 2, 3, 7, 8, 10]) == [[1, 3], [7, 8], [10, 10]]


def test_inapp_pipeline_handlers_registered():
    from tests.runtime_loader import runtime

    for name in (
        "rig_rest_dump",
        "rig_audit",
        "pose_keys_set",
        "fulcrum_spans_set",
        "glb_import",
        "viewport_set",
    ):
        assert name in runtime._HANDLERS


def test_block_poses_with_shipped_rest_file(fake):
    rig = Rig(json.loads(FIXTURE.read_text()))
    result = pt.block_poses([{"frame": 0, "pose": rig.rest_pose()}], rest_file="ue5_quinn")
    assert result["rest_source"] == "file:ue5_quinn"
    assert not [c for c in fake.calls if c[0] == "rig_rest_dump"]


def test_block_poses_passes_interpolation(fake):
    rig = Rig(json.loads(FIXTURE.read_text()))
    pt.block_poses(
        [{"frame": 0, "pose": rig.rest_pose()}], rest_file="ue5_quinn", interpolation="STEP"
    )
    _, params = [c for c in fake.calls if c[0] == "pose_keys_set"][0]
    assert params["interpolation"] == "STEP"


def test_inapp_interpolation_enum_rejects_unknown(csc_mock):
    from tests.runtime_loader import runtime

    csc_mock.layers.layer.Interpolation = type("Interp", (), {"BEZIER": 1, "STEP": 2})
    assert runtime._interpolation_enum("bezier") == 1
    with pytest.raises(ValueError, match="BEZIER"):
        runtime._interpolation_enum("smooth")


def _ballistic_tracks(frames, g, rise_scale=1.0, foot_slide=0.0):
    """Pelvis thrown at frame 10 and caught at frame 20; foot planted 0-9 and 21-30."""
    pelvis, foot = [], []
    for f in frames:
        if 10 <= f <= 20:
            t = f - 9  # frames since the last support frame
            y = 90 + rise_scale * (g * t * (12 - t) / 2)
        else:
            y = 90.0
        pelvis.append([0.0, y, float(f * 10)])
        foot.append([0.0, 8.0, 100.0 + (foot_slide * f if f <= 9 else 0.0)])
    return {"pelvis_MainPoint": pelvis, "foot_MainPoint_l": foot}


def test_lint_accepts_ballistic_arc():
    from marionette_mcp.motion_checks import lint_tracks

    frames = list(range(31))
    g = 1.0889
    problems = lint_tracks(
        _ballistic_tracks(frames, g),
        frames,
        {"foot_MainPoint_l": [[0, 9], [21, 30]]},
        "pelvis_MainPoint",
        g,
    )
    airborne = [p for p in problems if p["kind"] == "airborne_phase"]
    assert len(airborne) == 1 and "why" not in airborne[0]
    assert abs(airborne[0]["ratio"] - 1) < 0.1


def test_lint_flags_floaty_flight_and_sliding_foot():
    from marionette_mcp.motion_checks import lint_tracks

    frames = list(range(31))
    g = 1.0889
    problems = lint_tracks(
        _ballistic_tracks(frames, g, rise_scale=0.3, foot_slide=10.0),
        frames,
        {"foot_MainPoint_l": [[0, 9], [21, 30]]},
        "pelvis_MainPoint",
        g,
    )
    kinds = {p["kind"] for p in problems if "why" in p}
    assert kinds == {"planted_point_slides", "airborne_phase"}


def test_lint_ignores_a_short_stumble_gap_and_never_returns_infinity():
    import json

    from marionette_mcp.motion_checks import lint_tracks

    frames = list(range(11))
    # Feet change over at frame 5 with the centre of mass dropping 1.6 cm (a stumble).
    com = [[0.0, 95.0 - (1.6 if f == 5 else 0.0), float(f)] for f in frames]
    foot = [[0.0, 8.0, 0.0] for _ in frames]
    problems = lint_tracks(
        {"Center of mass": com, "foot_MainPoint_l": foot, "foot_MainPoint_r": foot},
        frames,
        {"foot_MainPoint_l": [[0, 4]], "foot_MainPoint_r": [[6, 10]]},
        "Center of mass",
        1.0889,
    )
    airborne = [p for p in problems if p["kind"] == "airborne_phase"]
    assert len(airborne) == 1 and "why" not in airborne[0]
    json.dumps(problems, allow_nan=False)


def test_use_scene_routes_data_and_guards_ui(fake, monkeypatch):
    original = fake.__call__

    def with_tabs(command, **params):
        if command == "scene_info":
            fake.calls.append((command, params))
            return {
                "scene_name": params.get("scene_name"),
                "current_tab": "Other.casc",
                "object_count": 3,
            }
        return original(command, **params)

    monkeypatch.setattr(pt, "_call", with_tabs)
    try:
        pt.use_scene("Quinn-Copy")
        pt.set_fulcrum_spans({"foot_MainPoint_l": [[1, 2]]})
        assert (
            "fulcrum_spans_set",
            {"spans": {"foot_MainPoint_l": [[1, 2]]}, "scene_name": "Quinn-Copy"},
        ) in fake.calls
        with pytest.raises(RuntimeError, match="visible tab"):
            pt.set_viewport(mode="View")
    finally:
        pt.use_scene(None)


def test_fulcrum_mismatch_warns(fake, monkeypatch):
    original = fake.__call__

    def collapsed(command, **params):
        if command == "fulcrum_spans_set":
            return {
                "frames": 40,
                "readback": {"foot_MainPoint_l": [[0, 14]]},
                "no_fulcrum_behaviour": [],
            }
        return original(command, **params)

    monkeypatch.setattr(pt, "_call", collapsed)
    result = pt.set_fulcrum_spans({"foot_MainPoint_l": [[12, 16]]})
    assert "foot_MainPoint_l" in result["mismatched"] and "keys" in result["warning"]


def test_inapp_exec_captures_stdout():
    from tests.runtime_loader import runtime

    code = "print('hi')\nresult = 42"
    reply = runtime._dispatch_legacy({"type": "exec_csc", "params": {"code": code}}, None)
    assert reply["status"] == "success"
    assert reply["result"]["stdout"] == "hi\n"
    assert reply["result"]["repr"] == "42"


def test_retime_moves_keys_and_resamples():
    from marionette_mcp.take_tools import retime_positions

    take = {0: {"p": [0.0, 0.0, 0.0]}, 10: {"p": [0.0, 0.0, 100.0]}}
    assert sorted(retime_positions(take, 2.0, every_frame=False)) == [0, 20]
    dense = {f: {"p": [0.0, 0.0, float(f)]} for f in range(0, 9)}
    out = retime_positions(dense, 0.25, every_frame=True)
    assert sorted(out) == [0, 1, 2] and out[1]["p"][2] == 4.0


def test_mirror_swaps_sides_and_reflects():
    from marionette_mcp.take_tools import mirror_positions

    take = {
        0: {
            "hand_MainPoint_l": [20.0, 90.0, 5.0],
            "hand_MainPoint_r": [-30.0, 100.0, 0.0],
            "pelvis_MainPoint": [2.0, 95.0, 0.0],
        }
    }
    out = mirror_positions(take)[0]
    assert out["hand_MainPoint_l"] == [30.0, 100.0, 0.0]
    assert out["hand_MainPoint_r"] == [-20.0, 90.0, 5.0]
    assert out["pelvis_MainPoint"] == [-2.0, 95.0, 0.0]


def test_scale_spans():
    from marionette_mcp.take_tools import _scale_spans

    assert _scale_spans({"foot": [[4, 8]], "hand": []}, 0.5, 0) == {"foot": [[2, 4]]}


def test_mirror_spans_clears_the_side_whose_partner_had_none():
    from marionette_mcp.take_tools import mirror_spans

    spans = {"hand_MainPoint_l": [[25, 29]], "hand_MainPoint_r": [], "missing_l": None}
    assert mirror_spans(spans) == {"hand_MainPoint_r": [[25, 29]], "hand_MainPoint_l": []}
    # only one side listed: the partner takes the spans and the listed side is cleared
    assert mirror_spans({"foot_MainPoint_l": [[0, 11]]}) == {
        "foot_MainPoint_r": [[0, 11]],
        "foot_MainPoint_l": [],
    }


def test_physics_pass_without_autophysics_on_is_not_a_full_pass(fake, monkeypatch, tmp_path):
    log = tmp_path / "cascadeur_log.log"
    log.write_text("")
    monkeypatch.setattr(pt, "CASCADEUR_LOG", log)
    original = fake.__call__
    written = {
        "AutoPhysicsTool.Snap to Auto Physics": "Command: Snap to autophysics\n",
        "View.FixCollisions": "Collision cleaning completed from 0 to 4 frames\n",
    }

    def cascadeur(command, **params):
        if command == "call_action":
            with log.open("a") as f:
                f.write(written.get(params["action_id"], ""))
        if command == "dialog_answer":
            return {"pressed": 1}
        if command == "dialogs_list":
            return {"dialogs": []}
        if command == "keys_report":
            return {"key_frames": [0, 4]}
        if command == "scene_timing":
            return {"frames": 5}
        return original(command, **params)

    monkeypatch.setattr(pt, "_call", cascadeur)
    result = pt.physics_pass(
        ["pelvis_MainPoint"], 0, 4, steps=["autophysics_snap", "collision_cleaning"], timeout_sec=2
    )
    assert result["counts_as_physics_pass"] is False


def _physics_log(fake, monkeypatch, tmp_path, script):
    """A fake Cascadeur whose log answers each action with the next line ``script`` gives."""
    log = tmp_path / "cascadeur_log.log"
    log.write_text("")
    monkeypatch.setattr(pt, "CASCADEUR_LOG", log)
    original = fake.__call__
    actions = []

    def cascadeur(command, **params):
        if command == "call_action":
            actions.append(params["action_id"])
            with log.open("a") as f:
                f.write(script(params["action_id"], actions))
            fake.calls.append((command, params))
            return {"ok": True}
        if command == "dialog_answer":
            return {"pressed": 1}
        if command == "dialogs_list":
            return {"dialogs": []}
        if command == "keys_report":
            return {"key_frames": [0, 4]}
        if command == "scene_timing":
            return {"frames": 5}
        return original(command, **params)

    monkeypatch.setattr(pt, "_call", cascadeur)
    return actions


SWITCH = "AutoPhysicsTool.Switch Auto Physics"
SNAP = "AutoPhysicsTool.Snap to Auto Physics"


def test_default_physics_pass_is_a_full_pass(fake, monkeypatch, tmp_path):
    def script(action, actions):
        return {
            SWITCH: "Autophysics core finished\n",
            SNAP: "Command: Snap to autophysics\n",
            "View.FixCollisions": "Collision cleaning completed from 0 to 4 frames\n",
        }[action]

    _physics_log(fake, monkeypatch, tmp_path, script)
    result = pt.physics_pass(["pelvis_MainPoint"], 0, 4, timeout_sec=3)
    assert [e["step"] for e in result["steps"]] == [
        "autophysics_on",
        "autophysics_snap",
        "collision_cleaning",
    ]
    assert result["steps"][0]["toggles"] == 1
    assert result["counts_as_physics_pass"] is True


def test_autophysics_already_on_is_toggled_back_on(fake, monkeypatch, tmp_path):
    def script(action, actions):
        if action == SWITCH:
            # The first toggle switches it off (no solve), the second back on.
            return "" if actions.count(SWITCH) == 1 else "Autophysics core finished\n"
        return {
            SNAP: "Command: Snap to autophysics\n",
            "View.FixCollisions": "Collision cleaning completed from 0 to 4 frames\n",
        }[action]

    actions = _physics_log(fake, monkeypatch, tmp_path, script)
    result = pt.physics_pass(["pelvis_MainPoint"], 0, 4, timeout_sec=1)
    on = result["steps"][0]
    assert on["toggles"] == 2 and on["solver_finished"] is True and on["ran"] is True
    assert "already on" in on["note"]
    assert actions.count(SWITCH) == 2
    assert result["counts_as_physics_pass"] is True


def test_snap_with_autophysics_off_switches_it_on_and_snaps_again(fake, monkeypatch, tmp_path):
    def script(action, actions):
        if action == SNAP:
            if SWITCH not in actions:
                return "[Error] No working Autophysics\n"
            return "Command: Snap to autophysics\n"
        return {
            SWITCH: "Autophysics core finished\n",
            "View.FixCollisions": "Collision cleaning completed from 0 to 4 frames\n",
        }[action]

    actions = _physics_log(fake, monkeypatch, tmp_path, script)
    result = pt.physics_pass(
        ["pelvis_MainPoint"], 0, 4, steps=["autophysics_snap", "collision_cleaning"], timeout_sec=3
    )
    snap = result["steps"][0]
    assert "No working Autophysics" in snap["recovered"]
    assert snap["ran"] is True
    assert actions == [SNAP, SWITCH, SNAP, "View.FixCollisions"]
    assert result["counts_as_physics_pass"] is True


def test_add_box_obstacle_reports_an_unregistered_collision_action(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    log = tmp_path / "cascadeur_log.log"
    log.write_text("")
    monkeypatch.setattr(pt, "CASCADEUR_LOG", log)
    original = fake.__call__

    def cascadeur(command, **params):
        if command == "call_action":
            with log.open("a") as f:
                f.write("Action manager does not contain id: " + params["action_id"] + "\n")
        return original(command, **params)

    monkeypatch.setattr(pt, "_call", cascadeur)
    result = pt.add_box_obstacle([-80, 0, 0], [80, 88, 45], name="Vault Box")
    assert result["kinematic_collision"].startswith("not added")


def test_ledger_key_follows_the_pinned_tab(monkeypatch):
    from unittest.mock import MagicMock

    from marionette_mcp import pass_ledger
    from marionette_mcp import server as srv

    conn = MagicMock(name="conn")
    conn.request = MagicMock(return_value={"repr": "'C:\\\\Temp\\\\take.casc'"})
    monkeypatch.setattr(srv, "_connection", lambda: conn)
    monkeypatch.setattr(pt, "_target_scene", "take.casc")
    monkeypatch.setattr(pass_ledger, "enabled", lambda: True)
    assert pt.scene_key() == "C:/Temp/take.casc"
    code = conn.request.call_args.args[1]["code"]
    assert "_name = 'take.casc'" in code and "get_path_name" in code
    assert srv.current_scene_name("take.casc") == pt.scene_key()


def test_preflight_warns_when_an_older_cascadeur_is_running(monkeypatch, tmp_path):
    monkeypatch.setattr(pt, "CASCADEUR_LOG", tmp_path / "none.log")

    class Conn:
        url = "http://127.0.0.1:8766"
        version = "2026.2.3"

        def health(self):
            return {"ok": True}

        def request(self, command, params):
            return {"pong": True, "has_scene": True, "cascadeur_version": self.version}

    conn = Conn()
    monkeypatch.setattr(pt, "_connection", lambda: conn)
    report = pt.cascadeur_preflight()
    assert report["ready"] is True and report["cascadeur_version"] == "2026.2.3"
    assert any("2026.2.3 is running" in w and "2026.3" in w for w in report["warnings"])
    conn.version = "2026.3.0"
    assert not any("is running" in w for w in pt.cascadeur_preflight()["warnings"])


def test_version_tuple_reads_cascadeurs_forms():
    assert pt.version_tuple("2026.2.3.0.16863") == (2026, 2, 3, 0, 16863)
    assert pt.version_tuple("v2026.3") == (2026, 3)
    assert pt.version_tuple("dev") is None and pt.version_tuple(None) is None


def test_cascys_rest_pose_ships():
    # Captured live from the untouched Cascy sample, so a scene that already has keys on
    # frame 0 can still be posed: block_poses(rest_file="cascy").
    rig, source = pt._rig(rest_file="cascy")
    assert source == "file:cascy" and rig.naming == "cascadeur"
    assert round(rig.ankle_height, 2) == 11.72 and round(rig.hip_height, 2) == 95.63
    pose = rig.solve(rig.rest_pose())
    assert pose["foot_MainPoint_l"] == [19.607, 11.72, -7.912]


def test_lint_reads_a_walk_in_place_against_its_glide():
    # Live: a sealed agent blocked a walk on the spot, lint_take said its planted feet slide
    # 42 cm (the treadmill glide itself), and it had to work out that the check was wrong.
    from marionette_mcp.motion_checks import lint_tracks

    frames = list(range(19))
    glide = [[13.0, 11.7 + (2.8 if f in (0, 18) else 0.0), 28.0 - 42.0 * f / 18] for f in frames]
    tracks = {"pelvis_MainPoint": [[0.0, 94.0, 0.0]] * 19, "foot_MainPoint_l": glide}
    args = (frames, {"foot_MainPoint_l": [[0, 18]]}, "pelvis_MainPoint", 1.0889)
    standing = [p for p in lint_tracks(tracks, *args) if "why" in p]
    assert standing[0]["drift_cm"] == 42.0 and "in_place=True" in standing[0]["why"]
    assert not [p for p in lint_tracks(tracks, *args, in_place=True) if "why" in p]
    # a foot that is held and then snapped back does stray from the glide
    held = [[13.0, 11.7, 28.0 if f < 12 else 28.0 - 42.0 * (f - 11) / 7] for f in frames]
    tracks["foot_MainPoint_l"] = held
    slips = [p for p in lint_tracks(tracks, *args, in_place=True) if "why" in p]
    assert slips and slips[0]["drift_cm"] > 20 and "steady glide" in slips[0]["why"]


def test_lint_in_place_measures_an_ankle_contact_at_its_heel():
    # Live at the tutorial's pace: ankles keyed exactly on the glide, yet the heel skated
    # while the foot rolled flat. The ankle is never what touches the floor.
    from marionette_mcp.motion_checks import heel_stand_ins, lint_tracks

    frames = list(range(13))
    heel = [[13.0, 2.4, 20.0 - 4.0 * f] for f in frames]  # rides the floor at one speed
    # The ankle travels over the heel as the foot rolls flat: 5 cm behind it at the strike.
    ankle = [[13.0, 11.7, 23.0 - 5.0 * max(0, 3 - f) / 3 - 4.0 * f] for f in frames]
    tracks = {
        "pelvis_MainPoint": [[0.0, 94.0, 0.0]] * 13,
        "foot_MainPoint_l": ankle,
        "foot_Self0Point_l": heel,
    }
    contacts = {"foot_MainPoint_l": [[0, 12]], "toe_MainPoint_l": [[3, 12]]}
    heels = heel_stand_ins(contacts, set(tracks))
    assert heels == {"foot_MainPoint_l": "foot_Self0Point_l"}
    assert heel_stand_ins(contacts, {"foot_MainPoint_l"}) == {}  # a rig without heel points
    args = (frames, contacts, "pelvis_MainPoint", 1.0889)
    at_ankle = [p for p in lint_tracks(tracks, *args, in_place=True) if "why" in p]
    assert at_ankle and at_ankle[0]["drift_cm"] > 2
    assert not [
        p for p in lint_tracks(tracks, *args, in_place=True, measured_at=heels) if "why" in p
    ]
    # and a heel that skates is named as such
    tracks["foot_Self0Point_l"] = [
        [13.0, 2.4, 20.0 - 4.0 * f - (3.0 if f < 3 else 0)] for f in frames
    ]
    skate = [p for p in lint_tracks(tracks, *args, in_place=True, measured_at=heels) if "why" in p]
    assert skate and "measured at its heel, foot_Self0Point_l" in skate[0]["why"]
    # standing still is still checked on the point that was named
    assert lint_tracks(tracks, *args, measured_at=heels)[0]["point"] == "foot_MainPoint_l"


def test_lint_take_reads_the_clip_and_the_contacts_from_the_scene(monkeypatch):
    # A sealed agent called lint_take with the contacts block_walk_cycle had just set; with
    # no arguments it now reads them back.
    from marionette_mcp import motion_checks as mc

    calls = []

    def fake(command, **params):
        calls.append((command, params))
        return {
            "scene_timing": {"frames": 33, "gravity_per_frame": 1.0889},
            "objects_list": {
                "objects": [{"name": n} for n in ("foot_MainPoint_l", "toe_MainPoint_l")]
            },
            "fulcrum_spans_get": {"spans": {"foot_MainPoint_l": [[0, 12]], "toe_MainPoint_l": []}},
        }[command]

    def sample(names, a, b, step):
        return {n: [[0.0, 94.0 if "pelvis" in n else 10.0, 0.0]] * (b - a + 1) for n in names}

    monkeypatch.setattr(mc, "_scall", fake)
    monkeypatch.setattr(mc, "_sample", sample)
    out = mc.lint_take()
    assert out["contacts_read_from_scene"] == {"foot_MainPoint_l": [[0, 12]]}
    assert out["clip_frames"] == 33 and out["passed"]
    assert ("fulcrum_spans_get", {"points": ["foot_MainPoint_l", "toe_MainPoint_l"]}) in calls

    monkeypatch.setattr(
        mc,
        "_scall",
        lambda command, **p: {"fulcrum_spans_get": {"spans": {"foot_MainPoint_l": []}}}.get(
            command, fake(command, **p)
        ),
    )
    with pytest.raises(ValueError, match="setup_contacts"):
        mc.lint_take()


def test_lint_take_tells_a_walk_on_the_spot_from_one_that_travels(monkeypatch):
    # Live E19/E20 (2026-12-02): lint_take() with no arguments read in_place as False and
    # flagged the treadmill glide of every planted foot as 42 to 75 cm of sliding.
    from marionette_mcp import motion_checks as mc

    spans = {"foot_MainPoint_l": [[0, 17]], "foot_MainPoint_r": [[15, 32]]}

    def track(name, f, on_the_spot):
        if "pelvis" in name:
            return [0.0, 94.0, 0.0 if on_the_spot else 4.3 * f]
        if "Self0" in name:  # the heel, 3 cm behind the ankle
            return track(name.replace("Self0Point", "MainPoint"), f, on_the_spot)[:2] + [
                track(name.replace("Self0Point", "MainPoint"), f, on_the_spot)[2] - 3.0
            ]
        a, b = spans[name.replace("Self0Point", "MainPoint")][0]
        g = min(max(f, a), b) - a
        start = 30.0 if name.endswith("_l") else 25.0
        if on_the_spot:
            return [10.0, 10.0, start - 4.3 * g]  # glides back with the floor
        return [10.0, 10.0, start + (0 if name.endswith("_l") else 70.0)]  # held still

    for on_the_spot in (True, False):
        names = ["foot_MainPoint_l", "foot_MainPoint_r", "foot_Self0Point_l", "foot_Self0Point_r"]

        def fake(command, **params):
            return {
                "scene_timing": {"frames": 33, "gravity_per_frame": 1.0889},
                "objects_list": {"objects": [{"name": n} for n in names]},
                "fulcrum_spans_get": {"spans": spans},
            }[command]

        def sample(objs, a, b, step, on_the_spot=on_the_spot):
            return {n: [track(n, f, on_the_spot) for f in range(a, b + 1)] for n in objs}

        monkeypatch.setattr(mc, "_scall", fake)
        monkeypatch.setattr(mc, "_sample", sample)
        out = mc.lint_take()
        assert out["in_place_detected"] is on_the_spot
        assert out["passed"], out["problems"]
        if on_the_spot:  # said outright, the old reading still applies
            assert not mc.lint_take(in_place=False)["passed"]
        assert "in_place_detected" not in mc.lint_take(in_place=on_the_spot)
