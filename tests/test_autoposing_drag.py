"""The AutoPosing drag: where the mouse goes, which camera sees the move, and the tool's report."""

from __future__ import annotations

import numpy as np
import pytest

from marionette_mcp import pipeline_tools as pt
from tests.runtime_loader import runtime

# Measured live on Cascadeur 2026.2.3 (2026-12-02): the viewport's window rect, and the
# pixel where a synthetic click selected the right hand's AutoPosing controller.
RECT = (0, 95, 1856, 1133)
FRONT = ([0, 110, 380], [0, 110, 0])
HAND = [-25.2, 96.6, -0.3]


def test_projection_matches_the_pixel_that_selected_the_hand_live():
    x, y = runtime._drag_project(HAND, *FRONT, RECT)
    assert (round(x), round(y)) == (788, 736)
    assert runtime._drag_project([0, 110, 500], *FRONT, RECT) is None  # behind the camera


@pytest.mark.parametrize(
    "target",
    [[-25.2, 126.6, -0.3], [-25.2, 96.6, 39.7], [-55.2, 110.0, 20.0]],
    ids=["up", "forward", "out and up"],
)
def test_camera_sees_the_move_flat_on_from_the_points_own_side(target):
    pelvis = [0.0, 95.0, 0.0]
    cam, look_at = runtime._drag_camera_for(HAND, target, pelvis)
    cam, look_at = np.array(cam), np.array(look_at)
    look = (look_at - cam) / np.linalg.norm(look_at - cam)
    move = np.array(target) - np.array(HAND)
    assert abs(look[1]) < 1e-9  # level
    assert abs(look @ move) < 1e-6  # the move lies in the view plane
    # The camera sits on the hand's side of the body (the right hand is at -X).
    outward = np.array(HAND) - np.array(pelvis)
    outward[1] = 0
    assert (cam - np.array(HAND)) @ outward > 0
    # Both ends are on screen, well inside the viewport.
    for p in (HAND, target):
        x, y = runtime._drag_project(p, cam, look_at, RECT)
        assert RECT[0] + 100 < x < RECT[0] + RECT[2] - 100
        assert RECT[1] + 100 < y < RECT[1] + RECT[3] - 100


# Cascy at rest, roughly: the hands hang beside the hips, and the pelvis has a direction
# controller in front of it. Both covered the pelvis in the live test from some views.
PELVIS = [0.0, 95.0, 0.0]
AROUND_PELVIS = {
    "direction_controller_pelvis": [0.0, 95.0, 12.0],
    "hand_MainPoint_r": HAND,
    "hand_MainPoint_l": [25.2, 96.6, -0.3],
    "stomach_MainPoint": [0.0, 110.0, 0.0],
}


def _px_gap(cam, a, b):
    pa = runtime._drag_project(a, cam["position"], cam["target"], RECT)
    pb = runtime._drag_project(b, cam["position"], cam["target"], RECT)
    return float(np.hypot(pa[0] - pb[0], pa[1] - pb[1]))


def test_camera_avoids_views_where_another_controller_covers_the_point():
    crouch = [0.0, 70.0, 0.0]
    flat = runtime._drag_camera_for(PELVIS, crouch, PELVIS)
    covered = {"position": flat[0], "target": flat[1]}
    # The plain flat-on view is the front view, where the direction controller is on top.
    assert _px_gap(covered, PELVIS, AROUND_PELVIS["direction_controller_pelvis"]) < 5

    cam = runtime._drag_pick_camera(PELVIS, crouch, AROUND_PELVIS, RECT, PELVIS)
    assert cam["clear"] and cam["clearance_px"] >= runtime._DRAG_CLEAR_PX
    for other in AROUND_PELVIS.values():
        assert _px_gap(cam, PELVIS, other) >= runtime._DRAG_CLEAR_PX
    assert cam["in_plane"] > 0.7  # and the drop is still seen nearly flat on
    for p in (PELVIS, crouch):
        x, y = runtime._drag_project(p, cam["position"], cam["target"], RECT)
        assert RECT[0] + 40 <= x <= RECT[0] + RECT[2] - 40
        assert RECT[1] + 40 <= y <= RECT[1] + RECT[3] - 40


def test_camera_keeps_the_flat_view_when_nothing_is_in_the_way():
    up = [HAND[0], HAND[1] + 30, HAND[2]]
    flat = runtime._drag_camera_for(HAND, up, PELVIS, runtime._DRAG_DISTANCES[0])
    cam = runtime._drag_pick_camera(HAND, up, {"foot_MainPoint_l": [10, 8, 0]}, RECT, PELVIS)
    assert cam["view"] == 0 and cam["in_plane"] == 1.0
    assert np.allclose(cam["position"], flat[0]) and np.allclose(cam["target"], flat[1])


def test_a_crowded_point_still_gets_a_view_that_sees_the_move():
    # Live, 98c952a: with pelvis_AdditionalPoint a few cm from the pelvis no view was clear,
    # the pick then went by clearance alone, and a sideways correction was "seen" end-on
    # (in_plane 0.031), so the drag was a few pixels long and moved nothing.
    crowd = dict(AROUND_PELVIS, pelvis_AdditionalPoint=[0.0, 95.5, 0.5])
    start, goal = [-13.6, 76.1, -5.2], [0.0, 70.0, 0.0]
    crowd = {k: [v[0] - 13.6, v[1] - 19, v[2] - 5.2] for k, v in crowd.items()}
    crowd["hand_MainPoint_r"], crowd["hand_MainPoint_l"] = [-30, 80, 10], [20, 80, 10]
    cam = runtime._drag_pick_camera(start, goal, crowd, RECT, start)
    assert cam["in_plane"] > 0.7
    a = runtime._drag_project(start, cam["position"], cam["target"], RECT)
    b = runtime._drag_project(goal, cam["position"], cam["target"], RECT)
    assert np.hypot(a[0] - b[0], a[1] - b[1]) > 60  # a drag long enough to mean something


def test_a_view_already_tried_is_not_offered_again():
    up = [HAND[0], HAND[1] + 30, HAND[2]]
    first = runtime._drag_pick_camera(HAND, up, AROUND_PELVIS, RECT, PELVIS)
    second = runtime._drag_pick_camera(
        HAND, up, AROUND_PELVIS, RECT, PELVIS, avoid_looks=[first["look"]]
    )
    angle = np.degrees(np.arccos(np.clip(np.dot(first["look"], second["look"]), -1, 1)))
    assert angle >= 40 and second["in_plane"] > 0.7
    # Every direction ruled out: say so instead of offering a tried view again.
    all_round = [
        [np.sin(a), -e, np.cos(a)] for a in np.radians(range(0, 360, 30)) for e in (0, 0.6)
    ]
    assert runtime._drag_pick_camera(HAND, up, {}, RECT, PELVIS, avoid_looks=all_round) is None


def test_a_learned_controller_belongs_to_one_rig(monkeypatch):
    import builtins

    monkeypatch.setattr(builtins, "_marionette_drag_ids", {}, raising=False)
    runtime._drag_known_ids()["pelvis_MainPoint"] = {"tool": "01f9", "object": "rig-a"}
    assert runtime._drag_known_id("pelvis_MainPoint", "rig-a") == "01f9"
    assert runtime._drag_known_id("pelvis_MainPoint", "rig-b") is None
    assert runtime._drag_known_id("hand_MainPoint_r", "rig-a") is None


def test_camera_says_so_when_a_controller_sits_exactly_on_the_point():
    cam = runtime._drag_pick_camera(PELVIS, [0, 70, 0], {"twin": list(PELVIS)}, RECT, PELVIS)
    assert cam["clear"] is False and cam["nearest"] == "twin" and cam["clearance_px"] == 0.0


class FakeCascadeur:
    """A rig whose chest follows the hand by a tenth when a drag runs, as AutoPosing does."""

    def __init__(
        self,
        active=True,
        follows=True,
        selects=True,
        minimized=False,
        dialog=None,
        saved=True,
        autosave=True,
    ):
        self.active, self.follows, self.selects = active, follows, selects
        self.minimized, self.dialog = minimized, dialog
        self.saved, self.autosave = saved, autosave
        # AutoPosing points as the scene's file has them: controller ids and locked frames.
        self.table = {
            "hand_MainPoint_r": {"tool": "5cc2230e", "locked": []},
            "hand_MainPoint_l": {"tool": "ebdfce50", "locked": []},
            "foot_MainPoint_l": {"tool": "79996d7d", "locked": list(range(61))},
        }
        self.reads: list[bool] = []
        self.prompt = None
        self.selectable, self.selected_tool = True, None
        self.at = {
            "hand_MainPoint_r": [-25.2, 96.6, -0.3],
            "hand_MainPoint_l": [25.2, 96.6, -0.3],
            "chest_MainPoint": [0.0, 130.0, 0.0],
            "clavicle_MainPoint_r": [-8.0, 145.0, 0.0],
            "foot_MainPoint_l": [10.0, 8.0, 0.0],
        }
        self.calls: list[tuple[str, dict]] = []
        self.status: dict = {"done": True}

    def read_table(self, fresh=True):
        """What ``_autoposing_table`` gives: ids need a saved file, locks a current one."""
        self.reads.append(fresh)
        if not self.saved:
            return None, "the scene is not saved to a .casc file yet (save_scene first)"
        if fresh and not self.autosave:
            return (
                None,
                "autosave is off (MARIONETTE_AUTOSAVE=0), so the file may be behind the scene",
            )
        return self.table, None

    def __call__(self, command, **params):
        params.pop("_ledger_edit", None)
        params.pop("_save", None)
        self.calls.append((command, params))
        if command == "window_state":
            state = "ApplicationActive" if self.active else "ApplicationInactive"
            return {
                "active": self.active,
                "exposed": not self.minimized,
                "minimized": self.minimized,
                "dialog": self.dialog,
                "application_state": state,
            }
        if command == "scene_info":
            return {"current_frame": 12}
        if command == "objects_list":
            return {"objects": [{"name": n} for n in self.at] + [{"name": "hand_r"}]}
        if command == "motion_sample":
            objs = {n: {"position": list(self.at[n])} for n in params["object_names"]}
            return {"frames": [{"frame": params["frame_start"], "objects": objs}]}
        if command == "autoposing_drag_start":
            if self.minimized:
                return {"started": False, "why": "hidden"}
            if not self.selects:
                self.status = {"done": True, "error": "RuntimeError: the click did not select"}
                return {"started": True}
            goal, hand = params["target"], self.at["hand_MainPoint_r"]
            step = [g - h for g, h in zip(goal, hand)]
            self.at["hand_MainPoint_r"] = list(goal)
            if self.follows:
                for n in ("chest_MainPoint", "clavicle_MainPoint_r"):
                    self.at[n] = [a + 0.1 * d for a, d in zip(self.at[n], step)]
            self.status = {
                "done": True,
                "error": None,
                "selected": [["Tool_object_id", "5cc", "AutoPosing"]],
            }
            return {"started": True}
        if command == "autoposing_drag_status":
            return dict(self.status, prompt=self.prompt)
        if command == "autoposing_select":
            self.selected_tool = params["tool_id"]
            return {"ok": self.selectable, "selected": [params["tool_id"]]}
        if command == "call_action" and params["action_id"] == "AutoPosingTool.SwitchLock":
            # SwitchLock toggles the selected controller on the current frame, and
            # Cascadeur re-predicts every point that is still unlocked.
            entry = next(e for e in self.table.values() if e["tool"] == self.selected_tool)
            entry["locked"] = sorted(set(entry["locked"]) ^ {12})
            if 12 not in self.table["hand_MainPoint_r"]["locked"]:
                self.at["hand_MainPoint_r"] = [-19.6, 107.6, 9.3]
        return {}


@pytest.fixture
def cascadeur(monkeypatch):
    def make(**kw):
        fake = FakeCascadeur(**kw)
        monkeypatch.setattr(pt, "_call", fake)
        monkeypatch.setattr(pt, "_autoposing_table", fake.read_table)
        monkeypatch.setattr(pt.time, "sleep", lambda s: None)
        return fake

    return make


def test_drag_reports_that_the_body_followed(cascadeur):
    fake = cascadeur()
    out = pt.drag_controller("hand_MainPoint_r", delta=[0, 30, 0])
    assert out["dragged"] and out["reached"] and out["body_followed"]
    assert out["goal"] == [-25.2, 126.6, -0.3] and out["frame"] == 12
    assert out["moved_cm"]["hand_MainPoint_r"] == 30.0
    assert out["moved_cm"]["chest_MainPoint"] == 3.0 and out["moved_cm"]["foot_MainPoint_l"] == 0.0
    commands = [c for c, _ in fake.calls]
    # The frame is keyed before the drag: a drag only edits a keyed frame.
    assert commands.index("keys_add") < commands.index("autoposing_drag_start")
    assert commands.count("autoposing_drag_start") == 1


def test_drag_works_while_another_window_is_in_front(cascadeur):
    # Checked live on 2026.2.3: 4 of 4 drags on a keyed frame re-posed the body while
    # Cascadeur was in the background. What an unkeyed frame does is nothing, hence keys_add.
    fake = cascadeur(active=False)
    out = pt.drag_controller("hand_MainPoint_r", delta=[0, 30, 0])
    assert out["dragged"] and out["reached"] and out["body_followed"]
    commands = [c for c, _ in fake.calls]
    assert commands.index("keys_add") < commands.index("autoposing_drag_start")


def test_drag_refuses_while_the_window_is_minimised(cascadeur):
    fake = cascadeur(minimized=True)
    out = pt.drag_controller("hand_MainPoint_r", delta=[0, 30, 0])
    assert out["dragged"] is False and "minimised" in out["why"]
    assert "does not have to be in front" in out["why"]
    assert [c for c, _ in fake.calls] == ["scene_info", "window_state"]  # nothing was changed


def test_drag_names_the_dialog_that_blocks_the_viewport(cascadeur):
    # Live: this prompt was open, Qt sent no mouse event to the main window, and every drag
    # came back as "the click did not select" with nothing wrong in the camera.
    prompt = {
        "title": "AutoPosing",
        "text": ["Adjust AutoPosing lock state to preserve current pose?"],
        "buttons": ["Yes - on all animation", "Yes", "No"],
    }
    fake = cascadeur(dialog=prompt)
    out = pt.drag_controller("hand_MainPoint_r", delta=[0, 30, 0])
    assert out["dragged"] is False
    assert "'AutoPosing' says: Adjust AutoPosing lock state" in out["why"]
    assert "answer_dialog" in out["why"] and "'Yes', 'No'" in out["why"]
    assert [c for c, _ in fake.calls] == ["scene_info", "window_state"]  # nothing was changed


def test_drag_says_when_only_the_point_moved_or_nothing_did(cascadeur):
    cascadeur(follows=False)
    alone = pt.drag_controller("hand_MainPoint_r", to=[-25.2, 126.6, -0.3])
    assert alone["dragged"] and alone["body_followed"] is False
    cascadeur(selects=False)
    missed = pt.drag_controller("hand_MainPoint_r", delta=[0, 30, 0])
    assert missed["dragged"] is False and "did not select" in missed["why"]
    assert len(missed["drags"]) == 1  # no second try at a drag that did nothing


def test_a_move_inside_the_tolerance_says_so_instead_of_blaming_the_frame(cascadeur):
    # Live: 1.0 cm asked with tolerance 1.0 came back as "selected but did not move".
    fake = cascadeur()
    out = pt.drag_controller("hand_MainPoint_r", delta=[0, 1, 0], tolerance_cm=1.0)
    assert out["dragged"] is False and out["reached"] and out["drags"] == []
    assert "already 1.0 cm from the goal" in out["why"] and "tolerance_cm" in out["why"]
    assert "autoposing_drag_start" not in [c for c, _ in fake.calls]


def test_drag_wants_one_goal_and_a_real_point(cascadeur):
    cascadeur()
    with pytest.raises(ValueError, match="exactly one"):
        pt.drag_controller("hand_MainPoint_r")
    with pytest.raises(ValueError, match="unknown point"):
        pt.drag_controller("elbow", delta=[0, 1, 0])


def test_drag_refuses_an_unsaved_scene_instead_of_dragging_blind(cascadeur):
    # Live, without the file's ids: a chest drag took the pelvis's controller and "reached"
    # by lifting the whole body. With no id to check the click against, nothing is dragged.
    fake = cascadeur(saved=False)
    out = pt.drag_controller("hand_MainPoint_r", delta=[0, 30, 0])
    assert out["dragged"] is False and "not saved" in out["why"] and "save_scene" in out["why"]
    commands = [c for c, _ in fake.calls]
    assert "keys_add" not in commands and "autoposing_drag_start" not in commands


def test_drag_reads_the_ids_with_autosave_off(cascadeur):
    # The ids never change, so the file as it is on disk will do: no save is asked for.
    fake = cascadeur(autosave=False)
    out = pt.drag_controller("hand_MainPoint_r", delta=[0, 30, 0])
    assert out["dragged"] and out["controller"] == "5cc2230e"
    assert fake.reads == [False]
    start = next(p for c, p in fake.calls if c == "autoposing_drag_start")
    assert start["tool_id"] == "5cc2230e"


def test_drag_refuses_a_point_that_has_no_autoposing_controller(cascadeur):
    fake = cascadeur()
    out = pt.drag_controller("chest_MainPoint", delta=[0, 5, 0])
    assert out["dragged"] is False and "no AutoPosing controller" in out["why"]
    assert "autoposing_drag_start" not in [c for c, _ in fake.calls]


def test_a_drag_that_stops_short_names_the_locked_points(cascadeur):
    # Live: with the hand locked a forearm drag moved 0.3 cm and stopped.
    fake = cascadeur(selects=False)
    out = pt.drag_controller("hand_MainPoint_r", delta=[0, 30, 0])
    assert out["reached"] is False and out["locked_on_frame"] == ["foot_MainPoint_l"]
    assert "lock_controllers" in out["stopped_short"]
    assert fake.reads == [False, True]  # the ids as they are, then the locks after a save


def test_locks_are_reported_for_the_frame(cascadeur):
    cascadeur()
    out = pt.autoposing_locks()
    assert out == {
        "frame": 12,
        "locked": ["foot_MainPoint_l"],
        "unlocked": ["hand_MainPoint_l", "hand_MainPoint_r"],
    }


def test_locks_say_why_they_cannot_be_read(cascadeur):
    cascadeur(saved=False)
    out = pt.autoposing_locks(frame=3)
    assert out["locked"] is None and "not saved" in out["why"]
    cascadeur(autosave=False)
    out = pt.autoposing_locks(frame=3)
    assert out["locked"] is None and "autosave is off" in out["why"]


def test_locking_toggles_only_what_differs_and_reports_what_shifted(cascadeur):
    fake = cascadeur()
    out = pt.lock_controllers(["hand_MainPoint_l", "foot_MainPoint_l"])
    assert out["changed"] == ["hand_MainPoint_l"] and out["already"] == ["foot_MainPoint_l"]
    assert out["locked_now"] == ["foot_MainPoint_l", "hand_MainPoint_l"] and not out["failed"]
    # The lock made Cascadeur re-predict the unlocked right hand (live: 15.8 cm).
    assert out["moved_cm"]["hand_MainPoint_r"] == pytest.approx(15.6, abs=0.3)
    assert out["moved_cm"].get("hand_MainPoint_l") is None
    switches = [p for c, p in fake.calls if c == "call_action"]
    assert len(switches) == 1  # the ankle was locked already: toggling it would unlock it
    commands = [c for c, _ in fake.calls]
    assert commands.index("keys_add") < commands.index("autoposing_select")

    again = pt.lock_controllers(["hand_MainPoint_l"], locked=False)
    assert again["changed"] == ["hand_MainPoint_l"] and again["locked_now"] == ["foot_MainPoint_l"]


def test_locking_reports_a_controller_it_could_not_select(cascadeur):
    fake = cascadeur()
    fake.selectable = False
    out = pt.lock_controllers(["hand_MainPoint_l"])
    assert out["changed"] == [] and "could not be selected" in out["failed"]["hand_MainPoint_l"]
    assert not [1 for c, _ in fake.calls if c == "call_action"]
    with pytest.raises(ValueError, match="not AutoPosing points"):
        pt.lock_controllers(["hand_r"])


def test_hold_locks_the_other_hand_before_the_drag_and_passes_the_file_id(cascadeur):
    fake = cascadeur()
    out = pt.drag_controller("hand_MainPoint_r", delta=[0, 30, 0], hold=["hand_MainPoint_l"])
    assert out["dragged"] and out["held"] == ["foot_MainPoint_l", "hand_MainPoint_l"]
    # "Up 30" is measured from where the hand was when asked, not from where the lock
    # change left it.
    assert out["goal"] == [-25.2, 126.6, -0.3]
    assert out["moved_cm"]["hand_MainPoint_l"] == 0.0
    commands = [c for c, _ in fake.calls]
    assert commands.index("call_action") < commands.index("autoposing_drag_start")
    start = next(p for c, p in fake.calls if c == "autoposing_drag_start")
    assert start["tool_id"] == "5cc2230e" and start["on_prompt"] == "Yes"


def test_hold_refuses_to_drag_when_the_lock_cannot_be_set(cascadeur):
    fake = cascadeur(autosave=False)  # the locks in the file may be behind the scene
    out = pt.drag_controller("hand_MainPoint_r", delta=[0, 30, 0], hold=["hand_MainPoint_l"])
    assert out["dragged"] is False and out["why"].startswith("hold: autosave is off")
    assert "autoposing_drag_start" not in [c for c, _ in fake.calls]


def test_the_lock_prompt_and_its_answer_are_in_the_reply(cascadeur):
    fake = cascadeur()
    fake.prompt = {"text": "Adjust AutoPosing lock state?", "answered": "No"}
    out = pt.drag_controller("hand_MainPoint_r", delta=[0, 30, 0], keep_pose=False)
    assert out["prompt"]["answered"] == "No"
    start = next(p for c, p in fake.calls if c == "autoposing_drag_start")
    assert start["on_prompt"] == "No" and start["tool_id"] == "5cc2230e"
