"""The in-app drag, step by step, against a stand-in for Cascadeur's window and Qt.

What is checked is the order of events the real handler sends: which clicks happen before
any button goes down, when it gives up, and that the camera always goes back.
"""

from __future__ import annotations

import builtins
import sys
import types

import numpy as np
import pytest

from tests.runtime_loader import runtime

RECT = (0, 95, 1856, 1133)
OWN, NEIGHBOUR, OTHER = "01f9efa9-own", "c5afc2bb-direction", "ebdfce50-hand-l"
START = [0.0, 95.0, 0.0]
USER_CAMERA = ([176.99, 286.13, 599.78], [-23.51, 69.0, -31.57])


class Camera:
    def __init__(self, position, target):
        self.position, self.target = np.array(position, float), np.array(target, float)


class Viewport:
    def __init__(self):
        self.camera = Camera(*USER_CAMERA)
        self.set_count = 0

    def set_mode_visualizers(self, mode):
        self.mode = mode

    def camera_struct(self):
        return Camera(self.camera.position.copy(), self.camera.target.copy())

    def set_camera_struct(self, cam):
        self.camera = Camera(cam.position, cam.target)
        self.set_count += 1


class Stage:
    """Cascadeur for one drag: scripted answers to each click, and a point that follows."""

    def __init__(self, monkeypatch, clicks, dialog=None, prompt_on_press=None):
        self.clicks = list(clicks)  # the controller id each successive click selects
        self.modal = None  # the dialog open right now; it swallows every mouse event
        self.prompt_on_press = prompt_on_press
        self.answers: list[tuple[str, str]] = []
        self.events: list[str] = []
        self.selected: list[str] = []
        self.at = list(START)
        self.goal: list[float] | None = None
        self.viewport = Viewport()
        self.timers: list = []
        self.clock = 0  # ms of event-loop time gone by
        self.timeline: list[tuple[str, int]] = []
        stage = self

        class QPoint:
            def __init__(self, x, y):
                self._x, self._y = x, y

            def x(self):
                return self._x

            def y(self):
                return self._y

        class QTest:
            @staticmethod
            def mouseClick(win, button, mods, p):
                if stage.modal:
                    return
                stage.events.append("click")
                stage.timeline.append(("click", stage.clock))
                picked = stage.clicks.pop(0)
                stage.selected = list(picked) if isinstance(picked, list) else [picked]
                stage.selected = [i for i in stage.selected if i]

            @staticmethod
            def mousePress(win, button, mods, p):
                if stage.modal:
                    return
                stage.events.append("press")
                if stage.prompt_on_press:  # Cascadeur asks on the first press, once
                    stage.modal, stage.prompt_on_press = stage.prompt_on_press, None

            @staticmethod
            def mouseMove(win, p):
                if not stage.modal:
                    stage.events.append("move")

            @staticmethod
            def mouseRelease(win, button, mods, p):
                if stage.modal:
                    return
                stage.events.append("release")
                dragged = stage.events[-6:-1] == ["press", *["move"] * 4]
                if stage.selected == [OWN] and dragged:
                    stage.at = list(stage.goal)

        class QTimer:
            @staticmethod
            def singleShot(ms, fn):
                stage.timers.append((ms, fn))

        qt = types.SimpleNamespace(LeftButton=1, NoModifier=0)
        core = types.ModuleType("PySide6.QtCore")
        core.QPoint, core.Qt, core.QTimer = QPoint, qt, QTimer
        test = types.ModuleType("PySide6.QtTest")
        test.QTest = QTest
        monkeypatch.setitem(sys.modules, "PySide6", types.ModuleType("PySide6"))
        monkeypatch.setitem(sys.modules, "PySide6.QtCore", core)
        monkeypatch.setitem(sys.modules, "PySide6.QtTest", test)

        import csc

        app = csc.app.get_application.return_value
        scene_view = app.current_scene.return_value
        scene_view.active_viewport.return_value.domain_viewport.return_value = self.viewport

        window = {"active": False, "exposed": True, "minimized": False, "dialog": dialog}
        others = {"direction_controller_pelvis": [0.0, 95.0, 12.0]}
        monkeypatch.setattr(runtime, "_drag_main_window", lambda: object())
        monkeypatch.setattr(runtime, "_drag_window_state", lambda win: dict(window))
        monkeypatch.setattr(runtime, "_drag_viewport_rect", lambda win: RECT)
        monkeypatch.setattr(runtime, "_objects_by_name", lambda scene: {"pelvis_MainPoint": "o1"})
        monkeypatch.setattr(runtime, "_id_str", lambda oid: f"rig-a/{oid}")
        monkeypatch.setattr(runtime, "_global_position", lambda scene, oid, frame: list(self.at))
        monkeypatch.setattr(runtime, "_drag_other_controllers", lambda *a: dict(others))
        monkeypatch.setattr(
            runtime,
            "_drag_selection",
            lambda scene: [("Tool_object_id", i, "AutoPosing") for i in self.selected],
        )

        def answer(title, button):
            self.answers.append((title, button))
            self.modal = None
            return 1

        monkeypatch.setattr(runtime, "_drag_blocking_dialog", lambda win: self.modal)
        monkeypatch.setattr(runtime, "_drag_answer_dialog", answer)
        monkeypatch.setattr(builtins, "_marionette_drag", None, raising=False)
        monkeypatch.setattr(builtins, "_marionette_drag_clicked", 0.0, raising=False)
        monkeypatch.setattr(builtins, "_marionette_drag_ids", {}, raising=False)

    def drag(self, delta=(0.0, -25.0, 0.0), **params):
        self.goal = [a + b for a, b in zip(START, delta)]
        scene = types.SimpleNamespace(get_current_frame=lambda: 30)
        reply = runtime._d_autoposing_drag_start(
            {"point": "pelvis_MainPoint", "target": self.goal, "steps": 4, **params}, scene
        )
        for _ in range(500):  # each timer is one turn of Cascadeur's event loop
            if not self.timers:
                break
            self.turn()
        return reply, runtime._d_autoposing_drag_status({}, scene)

    def turn(self):
        ms, fn = self.timers.pop(0)
        self.clock += ms
        fn()

    def know(self, tool=OWN):
        runtime._drag_known_ids()["pelvis_MainPoint"] = {"tool": tool, "object": "rig-a/o1"}

    def camera_is_back(self):
        cam = self.viewport.camera
        return np.allclose(cam.position, USER_CAMERA[0]) and np.allclose(cam.target, USER_CAMERA[1])


def test_first_drag_is_one_click_then_the_drag_and_it_learns_the_controller(monkeypatch):
    stage = Stage(monkeypatch, clicks=[OWN])
    reply, status = stage.drag()
    assert reply["started"] and status["done"] and status["error"] is None
    assert stage.events == ["click", "move", "press", *["move"] * 4, "release"]
    assert stage.at == stage.goal and status["end"] == stage.goal
    assert status["learned"] == OWN and status["views_tried"] == 1
    assert runtime._drag_known_id("pelvis_MainPoint", "rig-a/o1") == OWN
    assert stage.camera_is_back()


def test_a_drag_that_did_not_move_the_point_teaches_nothing(monkeypatch):
    # An unknown point whose click took a neighbour: the neighbour is dragged, the point
    # stays, and that controller must not be remembered as the point's own.
    stage = Stage(monkeypatch, clicks=[NEIGHBOUR])
    _, status = stage.drag()
    assert stage.at == START and status["learned"] is None
    assert runtime._drag_known_id("pelvis_MainPoint", "rig-a/o1") is None


def test_a_second_pass_waits_before_it_clicks_again(monkeypatch):
    import time

    stage = Stage(monkeypatch, clicks=[OWN, OWN])
    stage.drag()
    builtins._marionette_drag_clicked = time.monotonic()  # the first pass clicked just now
    stage.at, stage.clock = list(START), 0
    stage.timeline.clear()
    stage.drag()
    assert stage.timeline[0][0] == "click" and stage.timeline[0][1] >= 900


def test_a_chain_selected_by_a_double_click_is_never_dragged(monkeypatch):
    # Live, c3b3ca8: two quick clicks on one spot selected the pelvis and all 35 points
    # under it, and the drag then carried the whole rig along, feet through the floor.
    stage = Stage(monkeypatch, clicks=[[OWN, NEIGHBOUR, OTHER]] * 3)
    stage.know()
    _, status = stage.drag()
    assert "selected 3 controllers at once" in status["error"]
    assert "press" not in stage.events and stage.at == START


def test_clicks_are_spaced_out_so_they_are_not_a_double_click(monkeypatch):
    stage = Stage(monkeypatch, clicks=[NEIGHBOUR, OWN])
    stage.know()
    stage.drag()
    first, second = (i for i, e in enumerate(stage.timeline) if e[0] == "click")
    assert stage.timeline[second][1] - stage.timeline[first][1] >= 1000  # ms between clicks


def test_a_click_on_a_neighbour_is_tried_again_from_another_view(monkeypatch):
    # Live, run E: from the flat view the pelvis click took direction_controller_pelvis.
    stage = Stage(monkeypatch, clicks=[NEIGHBOUR, OWN])
    stage.know()
    _, status = stage.drag()
    assert status["error"] is None and stage.at == stage.goal
    assert status["views_tried"] == 2
    assert stage.events[:2] == ["click", "click"] and stage.events.count("press") == 1
    assert stage.camera_is_back()


def test_it_gives_up_after_three_views_without_pressing_a_button(monkeypatch):
    stage = Stage(monkeypatch, clicks=[NEIGHBOUR, NEIGHBOUR, NEIGHBOUR])
    stage.know()
    _, status = stage.drag()
    assert "landed on another controller" in status["error"]
    assert "nothing was dragged (tried 3 view(s))" in status["error"]
    assert stage.events == ["click", "click", "click"] and stage.at == START
    assert stage.camera_is_back()


def test_a_click_that_selects_nothing_is_reported_as_that(monkeypatch):
    stage = Stage(monkeypatch, clicks=[None, None, None])
    _, status = stage.drag()
    assert "the click did not select an AutoPosing controller" in status["error"]
    assert "press" not in stage.events and stage.events.count("click") == 3


def test_an_open_dialog_stops_it_before_any_click_or_camera_move(monkeypatch):
    stage = Stage(monkeypatch, clicks=[], dialog={"title": "AutoPosing", "buttons": ["Yes", "No"]})
    reply, _ = stage.drag()
    assert reply == {
        "started": False,
        "why": "dialog",
        "window": {
            "active": False,
            "exposed": True,
            "minimized": False,
            "dialog": {"title": "AutoPosing", "buttons": ["Yes", "No"]},
        },
    }
    assert stage.events == [] and stage.viewport.set_count == 0


def test_with_the_users_own_camera_it_neither_identifies_nor_changes_the_view(monkeypatch):
    stage = Stage(monkeypatch, clicks=[OWN])
    # A point in front of the user's camera, moved a little, so both ends are on screen.
    stage.at = [-23.5, 69.0, -31.5]
    START_BACKUP = list(stage.at)
    scene = types.SimpleNamespace(get_current_frame=lambda: 30)
    stage.goal = [START_BACKUP[0], START_BACKUP[1] + 20, START_BACKUP[2]]
    runtime._d_autoposing_drag_start(
        {"point": "pelvis_MainPoint", "target": stage.goal, "steps": 4, "set_camera": False},
        scene,
    )
    while stage.timers:
        stage.turn()
    status = runtime._d_autoposing_drag_status({}, scene)
    assert status["error"] is None and stage.events.count("click") == 1
    assert stage.viewport.set_count == 0 and stage.at == stage.goal


LOCK_PROMPT = {
    "title": "AutoPosing",
    "text": ["Adjust AutoPosing lock state to preserve current pose?", "Don't ask again"],
    "buttons": ["Yes - on all animation", "Yes", "No"],
}


@pytest.mark.parametrize("answer", ["Yes", "No"])
def test_the_lock_prompt_is_answered_and_the_drag_starts_over(monkeypatch, answer):
    # Live: on a frame keyed with a pose AutoPosing would not predict, the first press opens
    # this prompt and no mouse event reaches the viewport until it is answered.
    stage = Stage(monkeypatch, clicks=[OWN, OWN], prompt_on_press=dict(LOCK_PROMPT))
    stage.know()
    _, status = stage.drag(on_prompt=answer)
    assert stage.answers == [("AutoPosing", answer)]
    assert status["error"] is None and stage.at == stage.goal
    assert status["prompt"]["answered"] == answer
    # The question only: the checkbox label is not part of it.
    assert status["prompt"]["text"] == "Adjust AutoPosing lock state to preserve current pose?"
    # The interrupted press is let go, then: click, press, moves, release.
    assert stage.events == [
        "click", "move", "press", "release",
        "click", "move", "press", *["move"] * 4, "release",
    ]  # fmt: skip


def test_a_dialog_it_does_not_know_stops_the_drag_and_is_named(monkeypatch):
    other = {"title": "Save changes?", "text": ["Save before closing?"], "buttons": ["Save"]}
    stage = Stage(monkeypatch, clicks=[OWN], prompt_on_press=other)
    stage.know()
    _, status = stage.drag()
    assert status["error"] == "a Cascadeur dialog is open: 'Save changes?' Save before closing?"
    assert stage.answers == [] and stage.at == START


def test_a_prompt_that_comes_back_is_not_answered_twice(monkeypatch):
    stage = Stage(monkeypatch, clicks=[OWN, OWN], prompt_on_press=dict(LOCK_PROMPT))
    stage.know()

    def stubborn(title, button):
        stage.answers.append((title, button))  # pressed, but the dialog stays open
        return 1

    monkeypatch.setattr(runtime, "_drag_answer_dialog", stubborn)
    _, status = stage.drag()
    assert len(stage.answers) == 1 and "a Cascadeur dialog is open" in status["error"]


def test_a_controller_id_read_from_the_file_skips_the_identifying_clicks(monkeypatch):
    stage = Stage(monkeypatch, clicks=[OWN])
    _, status = stage.drag(tool_id=OWN)
    assert status["error"] is None and stage.events.count("click") == 1
    assert status["learned"] is None and stage.at == stage.goal


@pytest.mark.parametrize("already", [False, True])
def test_a_second_drag_cannot_start_while_one_is_running(monkeypatch, already):
    stage = Stage(monkeypatch, clicks=[OWN, OWN, OWN])
    if already:
        builtins._marionette_drag = {"done": False}
        with pytest.raises(RuntimeError, match="already running"):
            stage.drag()
    else:
        _, status = stage.drag()
        assert status["done"]


def test_the_prompts_question_is_its_text_not_its_first_button():
    # Live on 2026.2.3: the message box keeps its question in a "Button" item, so the reply
    # read {"text": "AutoPosing Don't ask again", "buttons": [<the question>, "Yes - on..."]}.
    question = (
        "Pose in the current frame is different from the AutoPosing prediction.\n"
        "Adjust AutoPosing lock state to preserve current pose?"
    )
    labels = [question, "Yes - on all animation", "Yes", "No"]
    texts = ["AutoPosing", question, "Yes - on all animation", "Yes", "No", "Don't ask again"]
    text, buttons = runtime._dialog_text_and_buttons("AutoPosing", texts, labels)
    assert buttons == ["Yes - on all animation", "Yes", "No"]
    assert text == [
        "Pose in the current frame is different from the AutoPosing prediction. "
        "Adjust AutoPosing lock state to preserve current pose?",
        "Don't ask again",
    ]


def test_the_status_says_which_controller_is_the_points_own(monkeypatch):
    stage = Stage(monkeypatch, clicks=[OWN])
    started, status = stage.drag(tool_id=OWN)
    assert started["known_controller"] == OWN and status["known_controller"] == OWN
