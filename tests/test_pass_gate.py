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


def _contacts(scene: str, *points: str, released: tuple[str, ...] = (), in_scene=None) -> None:
    time.sleep(0.02)
    pass_ledger.mark(
        scene,
        "contacts",
        {"points": sorted(points), "released": list(released), "in_scene": in_scene},
    )


def _edit(scene: str) -> None:
    time.sleep(0.02)
    pass_ledger.mark(scene, "edited", "pose_keys_set")


def _contacts_missing(scene: str) -> str | None:
    return pass_ledger.status(scene)["missing"].get("contacts")


def test_contacts_for_one_foot_do_not_cover_the_take_after_an_edit():
    # Live, 2026-12-03: after an edit, setup_contacts for the left foot alone marked the
    # whole step current, and the export gate opened with the right foot unpinned.
    scene = "walk.casc"
    _contacts(scene, "foot_MainPoint_l", "foot_MainPoint_r", "ball_MainPoint_l")
    assert _contacts_missing(scene) is None
    _edit(scene)
    assert "older than the last edit" in _contacts_missing(scene)

    _contacts(scene, "foot_MainPoint_l")
    why = _contacts_missing(scene)
    assert "foot_MainPoint_l only" in why
    assert "ball_MainPoint_l, foot_MainPoint_r had contacts" in why and "empty span list" in why

    # A second call adds to the first; the step is current once both cover everything.
    _contacts(scene, "foot_MainPoint_r")
    assert "ball_MainPoint_l" in _contacts_missing(scene)
    _contacts(scene, "ball_MainPoint_l")
    assert _contacts_missing(scene) is None
    assert pass_ledger.status(scene)["steps"]["contacts"]["detail"] == {
        "points": ["ball_MainPoint_l", "foot_MainPoint_l", "foot_MainPoint_r"],
        "active": ["ball_MainPoint_l", "foot_MainPoint_l", "foot_MainPoint_r"],
    }


def test_a_second_edit_does_not_forget_the_points_still_owed():
    # The fix-a-pose-and-retry loop: edit, set one foot, edit again, set that foot again.
    scene = "retry.casc"
    _contacts(scene, "foot_MainPoint_l", "foot_MainPoint_r")
    _edit(scene)
    _contacts(scene, "foot_MainPoint_l")
    assert "foot_MainPoint_r" in _contacts_missing(scene)
    _edit(scene)
    _contacts(scene, "foot_MainPoint_l")
    assert "foot_MainPoint_r" in _contacts_missing(scene)
    pass_ledger.mark(scene, "physics", {"complete": True})
    pass_ledger.mark(scene, "audit", {"passed": True})
    with pytest.raises(RuntimeError, match="foot_MainPoint_r"):
        pass_ledger.gate(scene, None)


def test_a_take_may_gain_contacts_and_the_first_set_is_taken_as_given():
    scene = "vault.casc"
    _edit(scene)
    _contacts(scene, "foot_MainPoint_l")  # nothing earlier to compare with
    assert _contacts_missing(scene) is None
    _edit(scene)
    _contacts(scene, "foot_MainPoint_l", "hand_MainPoint_l")  # one more than before
    assert _contacts_missing(scene) is None
    _edit(scene)
    _contacts(scene, "foot_MainPoint_l")
    assert "hand_MainPoint_l" in _contacts_missing(scene)


def test_a_released_point_is_not_asked_for_again():
    scene = "release.casc"
    _contacts(scene, "foot_MainPoint_l", "hand_MainPoint_l")
    _edit(scene)
    _contacts(scene, "foot_MainPoint_l", "hand_MainPoint_l", released=("hand_MainPoint_l",))
    assert _contacts_missing(scene) is None
    assert pass_ledger.status(scene)["steps"]["contacts"]["detail"]["active"] == [
        "foot_MainPoint_l"
    ]
    _edit(scene)
    _contacts(scene, "foot_MainPoint_l")  # the hand was released: the foot is all there is
    assert _contacts_missing(scene) is None


def test_a_point_the_scene_no_longer_has_is_dropped():
    # A record can outlive its rig: another file saved at the same path, or a rig that
    # spells its points the other way. Such a point could never be set again.
    scene = "reused.casc"
    _contacts(scene, "foot_MainPoint_l", "toe_MainPoint_l", "prop_point")
    _edit(scene)
    _contacts(
        scene, "foot_MainPoint_l", in_scene=["foot_MainPoint_l", "ball_MainPoint_l", "pelvis"]
    )
    assert _contacts_missing(scene) is None
    assert pass_ledger.status(scene)["steps"]["contacts"]["detail"]["active"] == [
        "foot_MainPoint_l"
    ]


def test_an_audit_older_than_the_contacts_is_stale_at_once():
    scene = "order.casc"
    _contacts(scene, "foot_MainPoint_l")
    pass_ledger.mark(scene, "physics", {"complete": True})
    pass_ledger.mark(scene, "audit", {"passed": True})
    assert pass_ledger.status(scene)["ready"]
    _contacts(scene, "foot_MainPoint_l")
    # Both, so an export forced with skip_pass_reason reports the audit as skipped too.
    assert set(pass_ledger.status(scene)["missing"]) == {"physics", "audit"}


def test_older_contacts_records_still_count():
    # Records from before points were tracked, and callers that give no point list.
    pass_ledger.mark("old.casc", "contacts", {})
    pass_ledger.mark("old.casc", "contacts", None)
    assert _contacts_missing("old.casc") is None
    # A record with points but no "active" list: every listed point had a contact.
    pass_ledger._save({"mid.casc": {"contacts": {"at": 1.0, "detail": {"points": ["a", "b"]}}}})
    _edit("mid.casc")
    _contacts("mid.casc", "a")
    assert "b had contacts" in _contacts_missing("mid.casc")


class _FakeConnection:
    """Answers the commands setup_contacts sends, so the real ledger marking runs."""

    url = "http://127.0.0.1:0"
    names = ("foot_MainPoint_l", "ball_MainPoint_l", "hand_MainPoint_l")

    def __init__(self):
        self.commands: list[tuple[str, dict]] = []
        self.fail_on: str | None = None

    def request(self, command, params=None):
        params = params or {}
        self.commands.append((command, params))
        if command == self.fail_on:
            raise RuntimeError(f"{command} failed in Cascadeur")
        if command == "exec_csc":
            return {"repr": "'C:/takes/vault.casc'", "stdout": ""}
        if command == "fulcrum_spans_set":
            unknown = sorted(set(params["spans"]) - set(self.names))
            if unknown:
                raise RuntimeError(f"unknown objects: {', '.join(unknown)}")
            return {"readback": {n: sorted(map(list, s)) for n, s in params["spans"].items()}}
        if command == "scene_timing":
            return {"frames": 20}
        if command == "behaviours_get":
            return {"objects": {params["object_names"][0]: {}}}
        if command == "objects_list":
            return {"objects": [{"name": n} for n in self.names]}
        return {}


@pytest.fixture
def live_path(monkeypatch):
    """setup_contacts through the real server._call, with only the connection faked."""
    from marionette_mcp import pipeline_tools as pt
    from marionette_mcp import server

    conn = _FakeConnection()
    monkeypatch.setattr(server, "_conn", conn)
    monkeypatch.setattr(pt, "_target_scene", None)
    return conn


SCENE = "C:/takes/vault.casc"


def test_contacts_set_over_two_calls_add_up(live_path):
    # Found live on 2026-12-08: setup_contacts recorded an edit of its own, so its second
    # call made the first one stale and the two never covered the take together.
    from marionette_mcp import rig_tools as rt
    from marionette_mcp import server

    rt.setup_contacts({"foot_MainPoint_l": [[0, 9]], "ball_MainPoint_l": [[0, 9]]})
    assert _contacts_missing(SCENE) is None
    assert "edited" not in pass_ledger.status(SCENE)["steps"]  # contacts are not an edit

    time.sleep(0.02)
    server._call("pose_keys_set", keys={})  # a real edit, through the real ledger path
    assert "older than the last edit" in _contacts_missing(SCENE)

    time.sleep(0.02)
    rt.setup_contacts({"foot_MainPoint_l": [[0, 9]]})
    assert "ball_MainPoint_l" in _contacts_missing(SCENE)
    time.sleep(0.02)
    rt.setup_contacts({"ball_MainPoint_l": []})
    assert _contacts_missing(SCENE) is None
    assert pass_ledger.status(SCENE)["steps"]["contacts"]["detail"]["active"] == [
        "foot_MainPoint_l"
    ]
    # Changing contacts still means the physics pass has to run again.
    pass_ledger.mark(SCENE, "physics", {"complete": True})
    time.sleep(0.02)
    rt.setup_contacts({"foot_MainPoint_l": [[0, 9]]})
    assert "contacts or physics settings" in pass_ledger.status(SCENE)["missing"]["physics"]


def test_the_ledger_records_the_rigs_own_spelling(live_path):
    # An Unreal rig says ball_; a caller may say toe_. The record has to hold the name
    # the scene has, or the same point would be owed under its other name.
    from marionette_mcp import rig_tools as rt

    out = rt.setup_contacts({"foot_MainPoint_l": [[0, 9]], "toe_MainPoint_l": [[0, 9]]})
    assert out["renamed"] == {"toe_MainPoint_l": "ball_MainPoint_l"}
    assert pass_ledger.status(SCENE)["steps"]["contacts"]["detail"]["points"] == [
        "ball_MainPoint_l",
        "foot_MainPoint_l",
    ]


@pytest.mark.parametrize(
    "contacts, fail_on",
    [
        # A misspelt point: the span keys are already added when Cascadeur refuses it.
        ({"foot_MainPoint_l": [[3, 5]], "typo_MainPoint_l": [[12, 15]]}, None),
        # A later command fails: the fulcrum spans are already rewritten.
        ({"foot_MainPoint_l": [[3, 5]], "hand_MainPoint_l": []}, "behaviour_set"),
    ],
)
def test_a_call_that_fails_partway_counts_as_an_edit(live_path, contacts, fail_on):
    from marionette_mcp import rig_tools as rt

    rt.setup_contacts({"foot_MainPoint_l": [[0, 9]]})
    pass_ledger.mark(SCENE, "physics", {"complete": True})
    pass_ledger.mark(SCENE, "audit", {"passed": True})
    assert pass_ledger.gate(SCENE, None) == {"pass_gate": "passed"}

    time.sleep(0.02)
    live_path.fail_on = fail_on
    with pytest.raises(RuntimeError):
        rt.setup_contacts(contacts)
    # The scene changed and no contacts step was recorded: nothing still passes.
    assert set(pass_ledger.status(SCENE)["missing"]) == {"contacts", "physics", "audit"}
    with pytest.raises(RuntimeError, match="Export refused"):
        pass_ledger.gate(SCENE, None)
