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

    def __init__(self, monkeypatch, clicks, dialog=None):
        self.clicks = list(clicks)  # the controller id each successive click selects
        self.events: list[str] = []
        self.selected: list[str] = []
        self.at = list(START)
        self.goal: list[float] | None = None
        self.viewport = Viewport()
        self.timers: list = []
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
                stage.events.append("click")
                picked = stage.clicks.pop(0)
                stage.selected = [picked] if picked else []

            @staticmethod
            def mousePress(win, button, mods, p):
                stage.events.append("press")

            @staticmethod
            def mouseMove(win, p):
                stage.events.append("move")

            @staticmethod
            def mouseRelease(win, button, mods, p):
                stage.events.append("release")
                if stage.selected == [OWN]:
                    stage.at = list(stage.goal)

        class QTimer:
            @staticmethod
            def singleShot(ms, fn):
                stage.timers.append(fn)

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
        monkeypatch.setattr(builtins, "_poppet_drag", None, raising=False)
        monkeypatch.setattr(builtins, "_poppet_drag_ids", {}, raising=False)

    def drag(self, delta=(0.0, -25.0, 0.0), **params):
        self.goal = [a + b for a, b in zip(START, delta)]
        scene = types.SimpleNamespace(get_current_frame=lambda: 30)
        reply = runtime._d_autoposing_drag_start(
            {"point": "pelvis_MainPoint", "target": self.goal, "steps": 4, **params}, scene
        )
        for _ in range(500):  # each timer is one turn of Cascadeur's event loop
            if not self.timers:
                break
            self.timers.pop(0)()
        return reply, runtime._d_autoposing_drag_status({}, scene)

    def know(self, tool=OWN):
        runtime._drag_known_ids()["pelvis_MainPoint"] = {"tool": tool, "object": "rig-a/o1"}

    def camera_is_back(self):
        cam = self.viewport.camera
        return np.allclose(cam.position, USER_CAMERA[0]) and np.allclose(cam.target, USER_CAMERA[1])


def test_first_drag_identifies_the_controller_from_two_views_then_drags(monkeypatch):
    stage = Stage(monkeypatch, clicks=[OWN, OWN, OWN])
    reply, status = stage.drag()
    assert reply["started"] and status["done"] and status["error"] is None
    # Two identifying clicks, the click before the drag, then one press, moves, one release.
    assert stage.events == ["click", "click", "click", "move", "press", *["move"] * 4, "release"]
    assert stage.at == stage.goal and status["end"] == stage.goal
    assert status["identified_by"] == "two views agreed" and status["views_tried"] == 1
    assert runtime._drag_known_id("pelvis_MainPoint", "rig-a/o1") == OWN
    assert stage.camera_is_back()


def test_a_third_view_settles_it_when_the_first_two_clicks_disagree(monkeypatch):
    stage = Stage(monkeypatch, clicks=[NEIGHBOUR, OWN, OWN, OWN])
    _, status = stage.drag()
    assert status["error"] is None and stage.at == stage.goal
    assert status["identify_clicks"] == [NEIGHBOUR[:8], OWN[:8], OWN[:8]]
    assert runtime._drag_known_id("pelvis_MainPoint", "rig-a/o1") == OWN


def test_nothing_is_dragged_when_no_two_views_agree(monkeypatch):
    stage = Stage(monkeypatch, clicks=[NEIGHBOUR, OWN, OTHER])
    _, status = stage.drag()
    assert "could not tell which controller is pelvis_MainPoint's own" in status["error"]
    assert "press" not in stage.events and stage.at == START
    assert stage.camera_is_back()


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
    assert "from 3 view(s); nothing was dragged" in status["error"]
    assert stage.events == ["click", "click", "click"] and stage.at == START
    assert stage.camera_is_back()


def test_a_click_that_selects_nothing_is_reported_as_that(monkeypatch):
    stage = Stage(monkeypatch, clicks=[None, None, None])
    _, status = stage.drag()
    assert status["error"].endswith("the click did not select an AutoPosing controller")
    assert "press" not in stage.events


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
        stage.timers.pop(0)()
    status = runtime._d_autoposing_drag_status({}, scene)
    assert status["error"] is None and stage.events.count("click") == 1
    assert stage.viewport.set_count == 0 and stage.at == stage.goal


@pytest.mark.parametrize("already", [False, True])
def test_a_second_drag_cannot_start_while_one_is_running(monkeypatch, already):
    stage = Stage(monkeypatch, clicks=[OWN, OWN, OWN])
    if already:
        builtins._poppet_drag = {"done": False}
        with pytest.raises(RuntimeError, match="already running"):
            stage.drag()
    else:
        _, status = stage.drag()
        assert status["done"]
