"""Autosave: every command that can change a scene is followed by a save of all open scenes."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest


@pytest.fixture
def stub(monkeypatch):
    from marionette_mcp import server as srv

    conn = MagicMock(name="conn")
    conn.request = MagicMock(return_value={"repr": "[]"})
    monkeypatch.setattr(srv, "_connection", lambda: conn)
    return conn, srv


@pytest.mark.autosave
def test_mutating_command_is_followed_by_autosave(stub):
    conn, srv = stub
    srv._call("pose_keys_set", keys={})
    commands = [c.args[0] for c in conn.request.call_args_list]
    assert commands == ["pose_keys_set", "exec_csc"]
    code = conn.request.call_args_list[1].args[1]["code"]
    assert ".save(" in code and "get_path_name" in code
    # An empty tab that was never saved is left alone.
    assert "get_objects()" in code and "continue" in code


@pytest.mark.autosave
def test_read_only_command_does_not_autosave(stub):
    conn, srv = stub
    srv._call("scene_info")
    assert [c.args[0] for c in conn.request.call_args_list] == ["scene_info"]


@pytest.mark.autosave
def test_failed_autosave_does_not_fail_the_tool(stub):
    conn, srv = stub

    def request(command, params):
        if command == "exec_csc":
            raise RuntimeError("Cascadeur went away")
        return {"ok": True}

    conn.request = MagicMock(side_effect=request)
    assert srv._call("keyframe_add", layer_id="x", frame=1) == {"ok": True}


def test_autosave_can_be_switched_off(stub):
    conn, srv = stub  # the autouse fixture sets MARIONETTE_AUTOSAVE=0
    srv._call("pose_keys_set", keys={})
    assert [c.args[0] for c in conn.request.call_args_list] == ["pose_keys_set"]


class Tabs:
    """A stand-in Cascadeur that crashes the way 2026.2.3 does when the visible tab is removed."""

    def __init__(self, tabs, visible):
        self.tabs = list(tabs)  # [name, path]
        self.visible = visible
        self.codes = []

    def request(self, command, params):
        import json
        import re

        code = params.get("code", "")
        self.codes.append(code)
        named = re.search(r"\.name\(\) == '([^']*)'", code)
        if "remove_application_scene" in code:
            name = named.group(1)
            done = name != self.visible and any(t[0] == name for t in self.tabs)
            if done:
                self.tabs = [t for t in self.tabs if t[0] != name]
            return {"stdout": json.dumps({"closed": done, "visible": self.visible})}
        if "set_current_scene" in code:
            self.visible = named.group(1)
            return {"repr": "None", "stdout": ""}
        if ".save(" in code:
            return {"repr": "[]", "stdout": ""}
        return {"stdout": json.dumps({"visible": self.visible, "tabs": self.tabs})}


@pytest.fixture
def tabs(monkeypatch):
    from marionette_mcp import server as srv

    fake = Tabs(
        [["mine", ""], ["walk-v01.casc", "/w/walk-v01.casc"], ["T1.casc", "/r/T1.casc"]], "T1.casc"
    )
    monkeypatch.setattr(srv, "_connection", lambda: fake)
    monkeypatch.setenv("MARIONETTE_CLOSE_TABS", "1")
    return fake, srv


@pytest.mark.autosave
def test_close_spare_tabs_saves_first_and_keeps_the_visible_tab(tabs):
    fake, srv = tabs
    out = srv.close_spare_tabs()
    assert ".save(" in fake.codes[0]
    assert out["closed"] == ["mine", "walk-v01.casc"] and out["kept"] == "T1.casc"
    assert [t[0] for t in fake.tabs] == ["T1.casc"]
    # One removal per call.
    assert all(c.count("remove_application_scene") <= 1 for c in fake.codes)


def test_close_tab_shows_another_tab_before_closing_the_visible_one(tabs):
    fake, srv = tabs
    out = srv.close_tab(path="/r/T1.casc", show="mine")
    assert out == {"closed": True, "tab": "T1.casc", "visible": "mine"}
    switch = next(i for i, c in enumerate(fake.codes) if "set_current_scene" in c)
    remove = next(i for i, c in enumerate(fake.codes) if "remove_application_scene" in c)
    assert switch < remove  # two separate calls, the switch first


def test_tabs_are_not_closed_from_a_script_by_default(tabs, monkeypatch):
    fake, srv = tabs
    monkeypatch.delenv("MARIONETTE_CLOSE_TABS")
    out = srv.close_spare_tabs()
    assert out["closed"] == [] and out["spare"] == ["mine", "walk-v01.casc"]
    assert "MARIONETTE_CLOSE_TABS=1" in out["note"]
    assert srv.close_tab(name="mine") == {"closed": False, "why": srv.CLOSING_OFF}
    assert not any("remove_application_scene" in c for c in fake.codes)
    assert len(fake.tabs) == 3


def test_close_tab_leaves_the_only_tab_open(monkeypatch):
    from marionette_mcp import server as srv

    monkeypatch.setenv("MARIONETTE_CLOSE_TABS", "1")

    fake = Tabs([["only", ""]], "only")
    monkeypatch.setattr(srv, "_connection", lambda: fake)
    out = srv.close_tab(name="only")
    assert out["closed"] is False and "only tab" in out["why"]
    assert not any("remove_application_scene" in c for c in fake.codes)
    assert srv.close_tab(name="gone")["why"] == "no such tab is open"
