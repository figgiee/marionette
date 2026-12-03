"""Saved scenes get names that say what they are, in one tidy layout."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from marionette_mcp import naming
from marionette_mcp import server as srv


def test_slug_and_generic_names():
    assert naming.slug("Ada: Dash Vault!") == "ada-dash-vault"
    for junk in ("scene", "Test 2", "untitled", "new_scene_3", "tmp", "v2", "a", "final-v03"):
        assert naming.is_generic(junk), junk
    for good in ("cascy-walk-cycle", "vault blocking", "after-physics", "T1 reach"):
        assert not naming.is_generic(good), good


def test_a_take_is_filed_under_its_project_and_versioned(tmp_path, monkeypatch):
    monkeypatch.setenv(naming.PROJECTS_ENV, str(tmp_path))
    first = naming.take_path("Cascy walk cycle", "Blocking")
    assert first == tmp_path / "cascy-walk-cycle" / "blocking-v01.casc"
    first.parent.mkdir(parents=True)
    first.write_text("")
    (first.parent / "blocking-pass-v07.casc").write_text("")  # another take, not ours
    assert naming.take_path("cascy-walk-cycle", "blocking") == first  # routine save: same file
    second = naming.take_path("cascy-walk-cycle", "blocking", new_version=True)
    assert second.name == "blocking-v02.casc"


def test_names_that_say_nothing_are_refused(tmp_path, monkeypatch):
    monkeypatch.setenv(naming.PROJECTS_ENV, str(tmp_path))
    with pytest.raises(ValueError, match="project 'test'"):
        naming.take_path("test", "blocking")
    with pytest.raises(ValueError, match="take 'scene'"):
        naming.take_path("cascy-walk-cycle", "scene")


@pytest.fixture
def conn(monkeypatch, tmp_path):
    monkeypatch.setenv("MARIONETTE_AUTOSAVE", "0")
    monkeypatch.setenv("MARIONETTE_LEDGER", "off")
    monkeypatch.setenv(naming.PROJECTS_ENV, str(tmp_path))
    fake = MagicMock()
    fake.request.side_effect = lambda command, params: {"path": params.get("path"), "exists": True}
    monkeypatch.setattr(srv, "_connection", lambda: fake)
    return fake


def test_save_scene_files_a_named_take(conn, tmp_path):
    out = srv.save_scene(project="cascy-walk-cycle", take="after physics")
    want = str(tmp_path / "cascy-walk-cycle" / "after-physics-v01.casc")
    conn.request.assert_any_call("save_scene", {"path": want})
    assert out["path"] == want and "name_note" not in out


def test_save_scene_nudges_on_a_meaningless_explicit_path(conn):
    out = srv.save_scene(path="C:/tmp/scene.casc")
    assert "save_scene(project=..., take=...)" in out["name_note"]
    assert "name_note" not in srv.save_scene(path="C:/work/cascy-walk-blocking.casc")


def test_save_scene_argument_rules(conn, monkeypatch):
    with pytest.raises(ValueError, match="not both"):
        srv.save_scene(path="C:/a.casc", project="cascy-walk-cycle", take="blocking")
    with pytest.raises(ValueError, match="go together"):
        srv.save_scene(project="cascy-walk-cycle")
    monkeypatch.setattr(srv, "current_scene_name", lambda: "Scene 1")
    with pytest.raises(ValueError, match="no file yet"):
        srv.save_scene()
    monkeypatch.setattr(srv, "current_scene_name", lambda: "C:/work/cascy-walk-blocking.casc")
    assert srv.save_scene()["path"] == "C:/work/cascy-walk-blocking.casc"


def test_autosave_files_unsaved_tabs_by_day_and_tab_name():
    code = srv._AUTOSAVE_CODE
    assert "'%Y-%m-%d'" in code and "'unsaved-'" in code and "untitled-%Y%m%d" not in code


@pytest.mark.ledger
def test_saving_under_a_new_name_moves_the_pin_and_the_pass_record(monkeypatch, tmp_path):
    """A model saved its scene as blocking-v01 mid-run; the pin and the ledger stayed behind."""
    from marionette_mcp import pass_ledger, pipeline_tools

    monkeypatch.setenv("MARIONETTE_AUTOSAVE", "0")
    monkeypatch.setenv(naming.PROJECTS_ENV, str(tmp_path))
    old = "C:/runs/walk_cycle-ai-take.casc"

    def request(command, params):
        if command == "scene_info":
            return {"scene_name": "walk_cycle-ai-take.casc"}
        if command == "exec_csc":
            return {"repr": repr(old)}
        return {"path": params.get("path"), "exists": True}

    fake = MagicMock()
    fake.request.side_effect = request
    monkeypatch.setattr(srv, "_connection", lambda: fake)
    monkeypatch.setattr(pipeline_tools, "_target_scene", "walk_cycle-ai-take.casc")
    pass_ledger.mark(old, "contacts", {"points": ["foot_l"]})

    out = srv.save_scene(project="cascy-walk-cycle", take="blocking")
    new = out["path"].replace("\\", "/")
    assert out["renamed_tab"] == {
        "from": "walk_cycle-ai-take.casc",
        "to": "blocking-v01.casc",
        "pass_record_moved": True,
        "pin_moved": True,
    }
    assert pipeline_tools._target_scene == "blocking-v01.casc"
    assert "contacts" in pass_ledger.status(new)["steps"]
    assert pass_ledger.status(old)["steps"] == {}
