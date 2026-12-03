"""Tutorial-parity checks: point lookup, the parabola fit, a check's logic, and the runner."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from marionette_mcp.bench import cli, parity

NAMES = [
    "EdgeView_hand_MainPoint_r<->forearm_MainPoint_r",  # a helper object, not a point
    "Center of Mass",
    "pelvis_MainPoint",
    "chest_MainPoint",
    "clavicle_MainPoint_r",
    "hand_MainPoint_r",
    "hand_r",  # a joint, not a MainPoint
    "foot_MainPoint_l",
    "foot_MainPoint_r",
]


def test_find_point_wants_a_main_point_with_every_part():
    assert parity.find_point(NAMES, "hand", "_r") == "hand_MainPoint_r"
    assert parity.find_point(NAMES, "foot", "_l") == "foot_MainPoint_l"
    assert parity.find_point(NAMES, "head") is None


def test_parabola_error_is_zero_on_a_true_arc_and_grows_with_a_kink():
    arc = [100 + 8 * t - 0.5 * t * t for t in range(15)]
    assert parity.parabola_error(arc) == pytest.approx(0.0, abs=1e-6)
    kinked = list(arc)
    kinked[7] += 6.0
    assert parity.parabola_error(kinked) > 3.0
    assert parity.parabola_error([1.0, 2.0]) == 0.0


class FakeScene:
    """Points stay where they are keyed; nothing else follows (what a script gets today)."""

    def __init__(self):
        self.names = NAMES
        self.pelvis = "pelvis_MainPoint"
        self.at = {n: [0.0, 100.0, 0.0] for n in NAMES}
        self.at["foot_MainPoint_l"] = [10.0, 8.0, 0.0]
        self.at["foot_MainPoint_r"] = [-10.0, 8.0, 0.0]

    def pos(self, points, frame):
        return {p: list(self.at[p]) for p in points}


def _fake_server(scene, monkeypatch, follow=None):
    def set_pos(name, frame, x, y, z):
        scene.at[name] = [x, y, z]
        for other, dy in (follow or {}).items():
            scene.at[other][1] += dy

    srv = SimpleNamespace(
        set_current_frame=lambda f: None,
        set_controller_position=set_pos,
        run_autoposing=lambda: {},
    )
    monkeypatch.setattr(parity, "_srv", lambda: srv)
    no_drag = {"dragged": False, "why": "Cascadeur's window is minimised"}
    monkeypatch.setattr(
        parity, "_pt", lambda: SimpleNamespace(drag_controller=lambda *a, **k: no_drag)
    )


def test_reach_fails_when_only_the_hand_moves(monkeypatch):
    scene = FakeScene()
    _fake_server(scene, monkeypatch)
    out = parity.check_reach(scene)
    assert out["passed"] is False
    assert out["measured"]["hand_error_cm"] == 0.0
    assert out["measured"]["moved_cm"]["chest_MainPoint"] == 0.0
    assert out["measured"]["posed_by"].startswith("set_controller_position (Cascadeur's window is")


def test_reach_passes_when_the_body_follows(monkeypatch):
    scene = FakeScene()
    follow = {"clavicle_MainPoint_r": 4.0, "chest_MainPoint": 2.5}
    _fake_server(scene, monkeypatch, follow=follow)
    assert parity.check_reach(scene)["passed"] is True


def _crouch_scene(monkeypatch, side_shift=0.0, knee_z=23.26):
    """A drag that gives the live half-squat: hips hinge, feet stay, pelvis maybe off-line."""
    scene = FakeScene()
    scene.names = [*NAMES, "calf_MainPoint_l", "toe_MainPoint_l"]
    # Cascy's left leg at rest, as measured live (the toe point is the ball of the foot).
    scene.at["foot_MainPoint_l"] = [19.61, 11.72, -7.91]
    scene.at["calf_MainPoint_l"] = [15.81, 51.13, 1.35]
    scene.at["toe_MainPoint_l"] = [21.23, 2.89, 6.67]
    _fake_server(scene, monkeypatch)

    def drag(name, to, frame, tolerance_cm):
        scene.at[name] = [to[0] + side_shift, to[1], to[2]]
        scene.at["chest_MainPoint"][2] += 10.5
        scene.at["calf_MainPoint_l"] = [15.8, 40.0, knee_z]
        return {"dragged": True}

    monkeypatch.setattr(parity, "_pt", lambda: SimpleNamespace(drag_controller=drag))
    return scene


def test_crouch_passes_when_the_pelvis_goes_straight_down(monkeypatch):
    out = parity.check_crouch(_crouch_scene(monkeypatch, side_shift=0.0))
    assert out["passed"] is True and out["measured"]["pelvis_error_cm"] == 0.0


def test_crouch_measures_the_knee_against_the_toe_tip_not_the_ball_of_the_foot(monkeypatch):
    # The live half-squat: knee 16.6 cm past the toe point, which is 9.6 cm past the shoe tip.
    measured = parity.check_crouch(_crouch_scene(monkeypatch))["measured"]
    assert measured["knee_past_ball_of_foot_cm"] == 16.59
    assert measured["knee_past_toe_cm"] == pytest.approx(9.6, abs=0.1)
    too_far = parity.check_crouch(_crouch_scene(monkeypatch, knee_z=26.0))
    assert too_far["passed"] is False and too_far["measured"]["knee_past_toe_cm"] > 10


def test_crouch_fails_when_the_pelvis_ends_off_to_one_side(monkeypatch):
    # Live, 98c952a: feet planted and hips hinged, but the pelvis sat 13.6 cm to one side.
    out = parity.check_crouch(_crouch_scene(monkeypatch, side_shift=13.6))
    assert out["passed"] is False and out["measured"]["pelvis_error_cm"] == 13.6
    assert out["measured"]["feet_moved_cm"] == 0.0


def test_reach_uses_the_drag_when_cascadeur_can_take_it(monkeypatch):
    scene = FakeScene()
    _fake_server(scene, monkeypatch)

    def drag(name, to, frame, tolerance_cm):
        scene.at[name] = list(to)
        scene.at["clavicle_MainPoint_r"][1] += 4.0
        scene.at["chest_MainPoint"][1] += 2.5
        return {"dragged": True}

    monkeypatch.setattr(parity, "_pt", lambda: SimpleNamespace(drag_controller=drag))
    out = parity.check_reach(scene)
    assert out["passed"] is True and out["measured"]["posed_by"] == "drag_controller"


def _stand_to_stand(foot_lift=0.0, hop=0.0, drift=0.0):
    """Pelvis and feet tracks for a 5-frame move 40 cm forward."""
    names = {
        "pelvis": "pelvis_MainPoint",
        "foot_l": "foot_MainPoint_l",
        "foot_r": "foot_MainPoint_r",
    }
    start = {
        "pelvis_MainPoint": [0, 95, 0],
        "foot_MainPoint_l": [10, 8, 0],
        "foot_MainPoint_r": [-10, 8, 0],
    }
    ends = {k: (v, [v[0], v[1], v[2] + 40.0]) for k, v in start.items()}
    before = {k: [[a + (b - a) * i / 4 for a, b in zip(*ends[k])] for i in range(5)] for k in ends}
    track = {k: [list(q) for q in v] for k, v in before.items()}
    track["foot_MainPoint_l"][2][1] += foot_lift + hop
    track["foot_MainPoint_r"][2][1] += hop
    track["pelvis_MainPoint"][2][1] += hop
    track["pelvis_MainPoint"][4][2] += drift
    return track, before, ends, names


def test_inbetween_wants_a_step_not_a_slide_or_a_jump():
    slide = parity.inbetween_verdict(*_stand_to_stand())
    assert slide["passed"] is False and slide["measured"]["foot_lift_cm"] == 0.0
    step = parity.inbetween_verdict(*_stand_to_stand(foot_lift=9.0))
    assert step["passed"] is True
    jump = parity.inbetween_verdict(*_stand_to_stand(foot_lift=5.0, hop=25.0))
    assert jump["passed"] is False and jump["measured"]["both_feet_off_floor_cm"] == 25.0
    moved_key = parity.inbetween_verdict(*_stand_to_stand(foot_lift=9.0, drift=3.0))
    assert moved_key["passed"] is False and moved_key["measured"]["key_drift_cm"] == 3.0


def test_run_parity_reports_every_status(monkeypatch, tmp_path):
    sample = tmp_path / "Cascy.casc"
    sample.write_text("scene", encoding="utf-8")
    from marionette_mcp import bench

    monkeypatch.setattr(bench, "find_scene", lambda spec: sample)
    monkeypatch.setenv("MARIONETTE_LEDGER", str(tmp_path / "ledger.json"))
    monkeypatch.setenv("MARIONETTE_CLOSE_TABS", "0")  # run_parity sets a default; keep it local

    class Opened:
        def __init__(self, sample, run_dir, check_id):
            self.check_id = check_id

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def broken(scene):
        raise LookupError("rig points not found: ['hand']")

    monkeypatch.setattr(parity, "Scene", Opened)
    monkeypatch.setattr(
        parity,
        "CHECKS",
        {
            "T1": ("passes", lambda s: {"passed": True, "measured": {"x": 1}}),
            "T2": ("fails", lambda s: {"passed": False, "measured": {}}),
            "T3": ("breaks", broken),
            "T7": ("needs a sign-in", None),
        },
    )
    preflight = {"signed_in": False}
    monkeypatch.setattr(
        parity, "_pt", lambda: SimpleNamespace(cascadeur_preflight=lambda: preflight)
    )

    results = parity.run_parity(tmp_path / "run")
    assert [r["status"] for r in results] == ["pass", "fail", "error", "skipped"]
    assert results[0]["measured"] == {"x": 1} and "passed" not in results[0]
    assert "rig points not found" in results[2]["why"]
    assert "sign-in" in results[3]["why"]

    only = parity.run_parity(tmp_path / "run", only=["T2"])
    assert [r["id"] for r in only] == ["T2"]

    preflight["signed_in"] = True
    assert parity.run_parity(tmp_path / "run", only=["T7"])[0]["status"] == "not automated"


def test_cli_parity_writes_parity_json(monkeypatch, tmp_path, capsys):
    rows = [
        {"id": "T3", "check": "grounded physics", "status": "pass", "measured": {}},
        {"id": "T7", "check": "unbaking", "status": "skipped", "why": parity.NEEDS_SIGN_IN},
    ]
    monkeypatch.setattr(parity, "run_parity", lambda run_dir, only: rows)
    (tmp_path / "run").mkdir()
    assert cli.main(["parity", "--only", "T3", "--run-dir", str(tmp_path / "run")]) == 0
    assert json.loads((tmp_path / "run" / "parity.json").read_text(encoding="utf-8")) == rows
    assert "1/1 pass (1 skipped)" in capsys.readouterr().out


def test_every_check_has_a_table_row():
    for cid in parity.CHECKS:
        assert f"\n{cid} " in parity.__doc__
