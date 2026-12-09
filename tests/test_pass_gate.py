"""Offline tests for the pass ledger, the export gate and take_audit's checks."""

from __future__ import annotations

import time

import pytest

from marionette_mcp import pass_ledger
from marionette_mcp.pass_tools import blade_points, floor_hits, held_jumps, planted_slides, rotate

pytestmark = pytest.mark.ledger


def test_export_refused_until_every_step_is_newer_than_the_last_edit():
    pass_ledger.mark("take.casc", "edited", "pose_keys_set")
    with pytest.raises(RuntimeError, match="contacts.*physics.*audit"):
        pass_ledger.gate("take.casc", None)
    time.sleep(0.05)
    pass_ledger.mark("take.casc", "contacts", {"points": ["foot_MainPoint_l"]})
    pass_ledger.mark("take.casc", "physics", {"complete": True})
    pass_ledger.mark("take.casc", "audit", {"passed": True})
    assert pass_ledger.gate("take.casc", None) == {"pass_gate": "passed"}
    time.sleep(0.05)
    pass_ledger.mark("take.casc", "edited", "retime")
    assert set(pass_ledger.status("take.casc")["missing"]) == {"contacts", "physics", "audit"}


def test_incomplete_physics_and_failed_audit_do_not_count():
    pass_ledger.mark("t.casc", "contacts", {})
    pass_ledger.mark("t.casc", "physics", {"complete": False})
    pass_ledger.mark("t.casc", "audit", {"passed": False})
    missing = pass_ledger.status("t.casc")["missing"]
    assert set(missing) == {"physics", "audit"}


def test_override_is_reported_back():
    out = pass_ledger.gate("never.casc", "pose library, no motion")
    assert out["pass_gate"] == "overridden"
    assert out["reason"] == "pose library, no motion"
    assert set(out["skipped"]) == {"contacts", "physics", "audit"}


def test_rotate_and_blade_tip():
    # 90 degrees about X turns -Y into -Z
    q = [2**-0.5, 0.0, 0.0, 2**-0.5]
    assert rotate(q, [0, -1, 0]) == pytest.approx([0, 0, -1])
    tip = blade_points([0, 100, 0], [0, 0, 0, 1], [0, -1, 0], 170)[-1]
    assert tip == pytest.approx([0, -70, 0])


def test_floor_runs_report_depth():
    heights = {0: 5.0, 1: -0.5, 2: -3.0, 3: -4.0, 4: 2.0, 5: -2.0}
    assert floor_hits(heights, 0.0, 1.0) == [[2, 3, 4.0], [5, 5, 2.0]]


def test_planted_foot_that_skates_is_found():
    track = {f: [0.0, 8.0, 0.0] for f in range(10)}
    for f in range(10):
        track[f] = [0.0, 8.0, 0.5 * f]  # creeps 0.5 cm a frame while low
    slides = planted_slides(track, 3.0, 1.0, 2.0)
    assert slides and slides[0]["slide_cm"] == pytest.approx(4.5)
    still = {f: [0.0, 8.0, 0.0] for f in range(10)}
    assert planted_slides(still, 3.0, 1.0, 2.0) == []


def test_held_jumps_ignore_adjacent_steps():
    full = {
        "layers": [
            {
                "name": "Arm_R",
                "key_frames": [0, 1, 5, 6],
                "interpolation": {
                    "0": "STEP",
                    "1": "Interpolation.STEP",
                    "5": "BEZIER",
                    "6": "STEP",
                },
            }
        ]
    }
    assert held_jumps(full) == [{"layer": "Arm_R", "from": 1, "to": 5}]


def test_audit_must_be_newer_than_the_physics_pass():
    pass_ledger.mark("a.casc", "contacts", {})
    pass_ledger.mark("a.casc", "audit", {"passed": True})
    time.sleep(0.05)
    pass_ledger.mark("a.casc", "physics", {"complete": True})
    assert set(pass_ledger.status("a.casc")["missing"]) == {"audit"}


def test_physics_settings_after_the_pass_require_physics_again_but_keep_contacts():
    pass_ledger.mark("b.casc", "edited", "pose_keys_set")
    time.sleep(0.05)
    pass_ledger.mark("b.casc", "contacts", {})
    time.sleep(0.05)
    pass_ledger.mark("b.casc", "physics", {"complete": True})
    time.sleep(0.05)
    pass_ledger.mark("b.casc", "physics_inputs", {})
    time.sleep(0.05)
    pass_ledger.mark("b.casc", "audit", {"passed": True})
    assert set(pass_ledger.status("b.casc")["missing"]) == {"physics"}


def test_a_physics_pass_on_stale_contacts_says_so():
    from marionette_mcp import pipeline_tools as pt

    pass_ledger.mark("walk.casc", "contacts", {"points": ["foot_MainPoint_l"]})
    pass_ledger.mark("walk.casc", "physics", {"complete": True})
    assert pt.stale_contacts_note("walk.casc") is None
    time.sleep(0.05)
    pass_ledger.mark("walk.casc", "edited", "pose_keys_set")
    pass_ledger.mark("walk.casc", "physics", {"complete": True})
    note = pt.stale_contacts_note("walk.casc")
    assert "older than the last edit" in note and "setup_contacts, then physics_pass" in note
    assert pt.stale_contacts_note(None) is None


def test_a_scene_can_be_pinned_by_its_file_path(monkeypatch):
    # Live: two open files named walk_cycle-ai-take.casc in different folders. The name
    # matched both and use_scene by path matched none.
    from marionette_mcp import pipeline_tools as pt

    path = "C:/runs/walk_cycle-0452/walk_cycle-ai-take.casc"
    seen = []

    def call(command, **params):
        seen.append((command, params))
        return {
            "scene_name": "walk_cycle-ai-take.casc",
            "current_tab": "walk_cycle-ai-take.casc",
            "current_tab_path": "C:\\runs\\judge-walk-E11\\walk_cycle-ai-take.casc",
        }

    monkeypatch.setattr(pt, "_call", call)
    monkeypatch.setattr(pt, "_target_scene", None)
    assert pt.use_scene(path)["pinned"] == path
    pt._scall("keys_report")
    assert seen[-1] == ("keys_report", {"scene_name": path})  # data tools follow the path
    # The visible tab has the same name but is the other file: UI tools refuse.
    with pytest.raises(RuntimeError, match="acts on the visible tab"):
        pt._scall("call_action", action_id="View.FixCollisions")
    assert pt.pin_is_visible(
        {"current_tab_path": "c:\\RUNS\\walk_cycle-0452\\walk_cycle-ai-take.casc"}
    )


def test_a_pinned_tab_and_the_visible_tab_share_one_ledger_entry(monkeypatch):
    """use_scene pins a tab by name; the export gate looks the tab up by path."""
    from marionette_mcp import server

    path = "C:/work/take.casc"

    class Conn:
        def request(self, command, params):
            code = params.get("code", "")
            if "scenes()" in code:  # a pinned tab name resolved to its file
                return {"repr": repr(path) if "'take.casc'" in code else "None"}
            if "current_scene()" in code:  # the visible tab
                return {"repr": repr(path)}
            return {}

    monkeypatch.setattr(server, "_connection", lambda: Conn())
    assert server.ledger_key("take.casc") == path
    assert server.ledger_key(None) == path
    assert server.ledger_key("other.casc") == "other.casc"


def _contacts(scene: str, *points: str) -> None:
    time.sleep(0.02)
    pass_ledger.mark(scene, "contacts", {"points": sorted(points)})


def test_contacts_for_one_foot_do_not_cover_the_take_after_an_edit():
    # Live, 2026-12-03: after an edit, setup_contacts for the left foot alone marked the
    # whole step current, and the export gate opened with the right foot unpinned.
    scene = "walk.casc"
    _contacts(scene, "foot_MainPoint_l", "foot_MainPoint_r", "ball_MainPoint_l")
    assert "contacts" not in pass_ledger.status(scene)["missing"]
    time.sleep(0.02)
    pass_ledger.mark(scene, "edited", "pose_keys_set")
    assert "older than the last edit" in pass_ledger.status(scene)["missing"]["contacts"]

    _contacts(scene, "foot_MainPoint_l")
    why = pass_ledger.status(scene)["missing"]["contacts"]
    assert "foot_MainPoint_l only" in why
    assert "ball_MainPoint_l, foot_MainPoint_r" in why and "empty span list" in why

    # A second call adds to the first; the step is current once both cover everything.
    _contacts(scene, "foot_MainPoint_r")
    assert "ball_MainPoint_l" in pass_ledger.status(scene)["missing"]["contacts"]
    _contacts(scene, "ball_MainPoint_l")
    assert "contacts" not in pass_ledger.status(scene)["missing"]
    assert pass_ledger.status(scene)["steps"]["contacts"]["detail"]["points"] == [
        "ball_MainPoint_l",
        "foot_MainPoint_l",
        "foot_MainPoint_r",
    ]


def test_a_take_may_gain_contacts_and_the_first_set_is_taken_as_given():
    scene = "vault.casc"
    pass_ledger.mark(scene, "edited", "pose_keys_set")
    _contacts(scene, "foot_MainPoint_l")  # nothing earlier to compare with
    assert "contacts" not in pass_ledger.status(scene)["missing"]
    time.sleep(0.02)
    pass_ledger.mark(scene, "edited", "pose_keys_set")
    _contacts(scene, "foot_MainPoint_l", "hand_MainPoint_l")  # one more than before
    assert "contacts" not in pass_ledger.status(scene)["missing"]
    # The next edit expects both, including the hand that was added.
    time.sleep(0.02)
    pass_ledger.mark(scene, "edited", "pose_keys_set")
    _contacts(scene, "foot_MainPoint_l")
    assert "hand_MainPoint_l" in pass_ledger.status(scene)["missing"]["contacts"]


def test_a_contacts_record_without_points_still_counts():
    # Older ledger entries, and callers that record no point list, keep working.
    pass_ledger.mark("old.casc", "contacts", {})
    pass_ledger.mark("old.casc", "contacts", None)
    assert "contacts" not in pass_ledger.status("old.casc")["missing"]


class _FakeConnection:
    """Answers the commands setup_contacts sends, so the real ledger marking runs."""

    url = "http://127.0.0.1:0"

    def __init__(self):
        self.commands: list[str] = []

    def request(self, command, params=None):
        self.commands.append(command)
        params = params or {}
        if command == "exec_csc":
            return {"repr": "'C:/takes/vault.casc'", "stdout": ""}
        if command == "fulcrum_spans_set":
            return {"readback": {n: sorted(map(list, s)) for n, s in params["spans"].items()}}
        if command == "scene_timing":
            return {"frames": 20}
        if command == "behaviours_get":
            return {"objects": {params["object_names"][0]: {}}}
        if command == "objects_list":
            return {"objects": [{"name": "foot_MainPoint_l"}, {"name": "ball_MainPoint_l"}]}
        if command == "rig_rest_dump":
            return {"points": {"ball_MainPoint_l": ["Point", 0, 0, 0]}}
        return {}


def test_contacts_set_over_two_calls_add_up(monkeypatch):
    # Found live on 2026-12-08: setup_contacts recorded an edit of its own, so its second
    # call made the first one stale and the two never covered the take together.
    from marionette_mcp import pipeline_tools as pt
    from marionette_mcp import rig_tools as rt
    from marionette_mcp import server

    conn = _FakeConnection()
    monkeypatch.setattr(server, "_conn", conn)
    monkeypatch.setattr(pt, "_target_scene", None)
    monkeypatch.setattr(rt, "_to_rig_names", lambda contacts: (contacts, {}))
    scene = "C:/takes/vault.casc"

    rt.setup_contacts({"foot_MainPoint_l": [[0, 9]], "ball_MainPoint_l": [[0, 9]]})
    assert "contacts" not in pass_ledger.status(scene)["missing"]
    assert "edited" not in pass_ledger.status(scene)["steps"]  # contacts are not an edit

    time.sleep(0.02)
    server._call("pose_keys_set", keys={})  # a real edit, through the real ledger path
    assert "older than the last edit" in pass_ledger.status(scene)["missing"]["contacts"]

    time.sleep(0.02)
    rt.setup_contacts({"foot_MainPoint_l": [[0, 9]]})
    assert "ball_MainPoint_l" in pass_ledger.status(scene)["missing"]["contacts"]
    time.sleep(0.02)
    rt.setup_contacts({"ball_MainPoint_l": []})
    assert "contacts" not in pass_ledger.status(scene)["missing"]
    # Changing contacts still means the physics pass has to run again.
    pass_ledger.mark(scene, "physics", {"complete": True})
    time.sleep(0.02)
    rt.setup_contacts({"foot_MainPoint_l": [[0, 9]]})
    assert "contacts or physics settings" in pass_ledger.status(scene)["missing"]["physics"]
