"""The knowledge layer: guide topics and the search over a Cascadeur install's stubs."""

from __future__ import annotations

import asyncio
import textwrap

import pytest

from marionette_mcp import knowledge
from marionette_mcp.instructions import INSTRUCTIONS

TOPICS = {
    "workflow",
    "reference",
    "autoposing",
    "posing",
    "contacts",
    "autophysics",
    "collision",
    "ik_fk",
    "timing",
    "api",
    "troubleshooting",
}


def test_every_topic_ships_and_is_named_in_the_instructions():
    assert TOPICS <= set(knowledge.guide_topics())
    for topic in TOPICS:
        assert topic in INSTRUCTIONS


def test_guide_tool_lists_topics_and_reads_one():
    index = knowledge.cascadeur_guide()
    assert "workflow" in index["topics"]
    text = knowledge.cascadeur_guide("autophysics")["text"]
    assert "Snap" in text and "physics_pass" in text


def test_guide_aliases_and_unknown_topic():
    assert "IK" in knowledge.cascadeur_guide("fk")["text"]
    assert "Fulcrum" in knowledge.cascadeur_guide("fulcrums")["text"]
    bad = knowledge.cascadeur_guide("nope")
    assert "error" in bad and "workflow" in bad["topics"]


def test_guide_names_only_tools_that_exist():
    """Every `tool_name(` the explainers tell the model to call must be a real tool."""
    import re

    from marionette_mcp.server import mcp

    tools = {t.name for t in asyncio.run(mcp.list_tools())}
    for topic in TOPICS:
        for name in re.findall(r"`([a-z_]+)\(", knowledge.read_guide(topic)):
            assert name in tools, f"{topic}.md names unknown tool {name}"


def test_guide_resources_registered():
    from marionette_mcp.server import mcp

    uris = {str(r.uri) for r in asyncio.run(mcp.list_resources())}
    assert "cascadeur://guide" in uris
    templates = {t.uriTemplate for t in asyncio.run(mcp.list_resource_templates())}
    assert "cascadeur://guide/{topic}" in templates


@pytest.fixture
def fake_install(tmp_path, monkeypatch):
    stubs = tmp_path / "resources" / "scripts" / "stubs" / "csc"
    (stubs / "model").mkdir(parents=True)
    (stubs / "__init__.pyi").write_text('"""Cascadeur scripting."""\n')
    (stubs / "model" / "__init__.pyi").write_text(
        textwrap.dedent('''
        """Model editing."""
        class ModelEditor:
            """Edits the scene model."""
            def set_fulcrum_state(self, point_id: int, frame: int, on: bool) -> None:
                """Turns a fulcrum point on or off at a frame.

                Changes only take effect at keys."""
                ...
            def get_behaviour(self, object_id: int, name: str) -> object: ...
            layer_count: int
        def find_object(name: str) -> int: ...
        class Fixation:
            Fulcrum: int
        class AutoPhysicTool:
            """AutoPhysics editor."""
            def turn_off_all_fulcrum_points(self) -> None: ...
        class AutoPosingTool:
            def auto_posing_update(self) -> None: ...
    ''')
    )
    scripts = tmp_path / "resources" / "scripts" / "python" / "commands"
    scripts.mkdir(parents=True)
    (scripts / "fix.py").write_text(
        "import csc\n\n\ndef run(scene):\n"
        "    editor.set_fulcrum_state(pid, 3, True)\n"
        "    editor.set_fulcrum_state(pid, 4, True)\n"
        "    x = 1\n"
        "    editor.set_fulcrum_state(pid, 6, True)\n"
        + "\n" * 20
        + "    editor.set_fulcrum_state(pid, 9, False)\n"
    )
    monkeypatch.setenv(knowledge.INSTALL_ENV, str(tmp_path))
    knowledge._stub_index.cache_clear()
    return tmp_path


def test_search_finds_methods_with_signatures(fake_install):
    out = knowledge.search_cascadeur_api("fulcrum")
    top = out["api"][0]
    assert top["name"] == "csc.model.ModelEditor.set_fulcrum_state"
    assert top["signature"].startswith("def set_fulcrum_state(self, point_id: int")
    assert top["doc"] == "Turns a fulcrum point on or off at a frame."
    assert top["where"].endswith(":5")


def test_search_needs_every_word(fake_install):
    assert knowledge.search_cascadeur_api("fulcrum behaviour")["api"] == []
    names = [h["name"] for h in knowledge.search_cascadeur_api("model editor")["api"]]
    assert "csc.model.ModelEditor" in names


def test_search_scripts_returns_usage(fake_install):
    out = knowledge.search_cascadeur_api("set_fulcrum_state", kind="scripts")
    assert out["scripts"][0]["where"].endswith("fix.py:5")
    assert "set_fulcrum_state(pid, 3, True)" in out["scripts"][0]["code"]


def test_search_bad_kind_and_no_match(fake_install):
    assert "error" in knowledge.search_cascadeur_api("x", kind="docs")
    assert "hint" in knowledge.search_cascadeur_api("zzzz")


def test_get_api_class_lists_members(fake_install):
    out = knowledge.get_cascadeur_api("ModelEditor")
    assert out["name"] == "csc.model.ModelEditor"
    members = {m["name"]: m for m in out["members"]}
    assert set(members) == {"set_fulcrum_state", "get_behaviour", "layer_count"}
    assert members["layer_count"]["kind"] == "attribute"


def test_get_api_full_docstring_and_misses(fake_install):
    out = knowledge.get_cascadeur_api("ModelEditor.set_fulcrum_state")
    assert "only take effect at keys" in out["doc"]
    miss = knowledge.get_cascadeur_api("ModelEditr")
    assert "error" in miss and "did_you_mean" in miss
    module = knowledge.get_cascadeur_api("csc.model")
    assert {m["name"] for m in module["members"]} == {
        "ModelEditor",
        "find_object",
        "Fixation",
        "AutoPhysicTool",
        "AutoPosingTool",
    }


def test_missing_install_is_actionable(tmp_path, monkeypatch):
    monkeypatch.setenv(knowledge.INSTALL_ENV, str(tmp_path / "nowhere"))
    monkeypatch.setattr(knowledge, "install_candidates", lambda: [tmp_path / "nowhere"])
    out = knowledge.search_cascadeur_api("fulcrum")
    assert out["error"] == "Cascadeur install not found."
    assert knowledge.INSTALL_ENV in out["fix"]


def test_search_matches_plurals_and_underscores(fake_install):
    """'autophysics' must find AutoPhysicTool; 'auto posing' must find AutoPosingTool."""
    names = [h["name"] for h in knowledge.search_cascadeur_api("autophysics")["api"]]
    assert names[0] == "csc.model.AutoPhysicTool"
    names = [h["name"] for h in knowledge.search_cascadeur_api("autoposing")["api"]]
    assert "csc.model.AutoPosingTool" in names
    assert "csc.model.AutoPosingTool.auto_posing_update" in names


def test_search_ranks_enum_values_below_classes_and_methods(fake_install):
    hits = knowledge.search_cascadeur_api("fulcrum")["api"]
    assert hits[-1]["name"] == "csc.model.Fixation.Fulcrum"
    assert hits[0]["kind"] == "method"


def test_search_scripts_merges_nearby_matches(fake_install):
    hits = knowledge.search_cascadeur_api("set_fulcrum_state", kind="scripts")["scripts"]
    assert [h["match_lines"] for h in hits] == [[5, 6, 8], [29]]


def test_short_words_match_whole_words_only(fake_install):
    """'pin' must not match inside 'typing' or 'mapping'."""
    hits = knowledge.search_stubs(fake_install, "pin", 20)
    assert all("typing" not in h["name"].lower() for h in hits)
    words = knowledge._words("set_pin_typingMode ObjectId")
    assert words == ["set", "pin", "typing", "mode", "object", "id"]
    assert knowledge._contains("pin", "setpintypingmode", words)
    assert not knowledge._contains("pin", "typingmode", knowledge._words("typingMode"))


def _install(root, age_s: float):
    import os
    import time

    scripts = root / "resources" / "scripts"
    scripts.mkdir(parents=True)
    exe = root / "cascadeur.exe"
    exe.write_text("")
    stamp = time.time() - age_s
    for item in (exe, scripts):
        os.utime(item, (stamp, stamp))
    return root


def test_the_newest_install_wins_when_two_sit_side_by_side(tmp_path, monkeypatch):
    old = _install(tmp_path / "local" / "Cascadeur", age_s=90 * 86400)
    new = _install(tmp_path / "program files" / "Cascadeur", age_s=60)
    monkeypatch.delenv(knowledge.INSTALL_ENV, raising=False)
    monkeypatch.setattr(knowledge, "install_candidates", lambda: [old, new, tmp_path / "none"])
    assert knowledge.find_install() == new
    monkeypatch.setattr(knowledge, "install_candidates", lambda: [new, old])
    assert knowledge.find_install() == new


def test_cascadeur_dir_pins_the_install(tmp_path, monkeypatch):
    pinned = _install(tmp_path / "pinned", age_s=365 * 86400)
    monkeypatch.setenv(knowledge.INSTALL_ENV, str(pinned))
    assert knowledge.install_candidates() == [pinned]
    assert knowledge.find_install() == pinned


def test_posing_guide_documents_every_key_the_solver_reads():
    """The pose spec used to live only in posing.py, which a sealed model cannot read."""
    import inspect
    import re

    from marionette_mcp import pipeline_tools, posing

    text = knowledge.cascadeur_guide("walk")["text"]  # alias for "posing"
    doc = pipeline_tools.block_poses.__doc__
    source = inspect.getsource(posing)
    keys = set(re.findall(r'pose(?:\.get\(|\[)"([a-z_]+)"', source))
    assert {"pelvis", "pelvis_rot", "chest_rot", "head_world"} <= keys
    sided = set(re.findall(r'"([a-z_]+_)" \+ s', source)) & {
        "clav_",
        "hand_",
        "elbow_",
        "hand_rot_",
        "hand_world_",
        "foot_",
        "knee_",
        "foot_rot_",
        "toe_",
    }
    assert len(sided) == 9
    for key in keys | {s + "l" for s in sided}:
        assert key in text, f"posing.md does not mention {key}"
        assert key in doc or key.removesuffix("_l") in doc, f"block_poses doc misses {key}"
    assert "set_autophysics_frames" in text and "priority_frame=True" in text
