"""Typed results: the tools an agent reads field by field declare and keep their shape.

Each test calls a tool the way a client does (``mcp.call_tool``), with the scene faked, and
checks the structured reply against the ``outputSchema`` the same tool lists.
"""

from __future__ import annotations

import asyncio
import json

import jsonschema
import pytest

from marionette_mcp import digest as dg
from marionette_mcp import motion_checks as mc
from marionette_mcp import pass_ledger, pass_tools, results
from marionette_mcp import pipeline_tools as pt
from marionette_mcp import rig_tools as rt
from marionette_mcp.cascadeur_connection import CascadeurScriptError, real_traceback
from marionette_mcp.server import mcp

from .test_pipeline_tools import FakeCascadeur, quinn_rest  # noqa: F401  (fixture)

TYPED = {
    "take_audit",
    "lint_take",
    "pass_status",
    "digest_take",
    "compare_digests",
    "physics_pass",
    "rig_audit",
}


def _tools() -> dict:
    return {t.name: t for t in asyncio.run(mcp.list_tools())}


def call(name: str, **arguments) -> dict:
    """Call a tool as a client does and return its structured reply, checked against its schema."""
    content, structured = asyncio.run(mcp.call_tool(name, arguments))
    jsonschema.validate(structured, _tools()[name].outputSchema)
    # The text block carries the same reply for clients that ignore structured content.
    assert json.loads(content[0].text) == structured
    return structured


def test_the_typed_tools_list_an_output_schema():
    tools = _tools()
    assert {name for name, tool in tools.items() if tool.outputSchema} == TYPED
    for name in TYPED:
        schema = tools[name].outputSchema
        assert schema["type"] == "object" and schema["required"], name
        # Every declared field says what it is for or is self-evident; none is untyped.
        assert all(prop for prop in schema["properties"].values()), name
    assert "passed" in tools["take_audit"].outputSchema["required"]
    assert "counts_as_physics_pass" in tools["physics_pass"].outputSchema["required"]


@pytest.fixture
def fake(monkeypatch, quinn_rest):  # noqa: F811
    f = FakeCascadeur(quinn_rest)
    monkeypatch.setattr(pt, "_call", f)
    pt._rig_cache.clear()
    return f


@pytest.mark.ledger
def test_pass_status(monkeypatch):
    monkeypatch.setattr("marionette_mcp.server.current_scene_name", lambda name=None: "C:/t.casc")
    monkeypatch.setattr("marionette_mcp.server.pinned_scene", lambda: None)
    pass_ledger.mark("C:/t.casc", "contacts")
    out = call("pass_status")
    assert out["scene"] == "C:/t.casc" and out["ready"] is False
    assert set(out["missing"]) == {"physics", "audit"}
    assert "contacts" in out["steps"]


def test_rig_audit_is_a_summary_unless_detail_is_asked(fake, monkeypatch):
    original = fake.__call__

    def cascadeur(command, **params):
        out = original(command, **params)
        if command == "rig_audit":
            out.update(
                object_count=340,
                types={"Joint": 91, "Point": 249},
                joint_count=91,
                extra_joints=["twist_01_l", "twist_01_r"],
                names_by_type={"Point": [f"p{i}" for i in range(249)]},
            )
        return out

    monkeypatch.setattr(pt, "_call", cascadeur)
    out = call("rig_audit")
    assert out["passed"] is True and out["extra_joint_count"] == 2
    assert out["types"] == {"Joint": 91, "Point": 249}
    assert "names_by_type" not in out and "extra_joints" not in out
    assert len(json.dumps(out)) < 1500

    full = call("rig_audit", detail=True)
    assert full["extra_joints"] == ["twist_01_l", "twist_01_r"]
    assert len(full["names_by_type"]["Point"]) == 249


def test_physics_pass(fake, monkeypatch, tmp_path):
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
            return {"pressed": 1}
        if command == "dialogs_list":
            return {"dialogs": []}
        if command == "keys_report":
            return {"key_frames": [0, 4]}
        if command == "scene_timing":
            return {"frames": 5}
        return original(command, **params)

    monkeypatch.setattr(pt, "_call", cascadeur)
    out = call(
        "physics_pass", objects=["pelvis_MainPoint"], frame_start=0, frame_end=4, timeout_sec=5
    )
    assert out["counts_as_physics_pass"] is True and out["steps_not_run"] == []
    assert [s["step"] for s in out["steps"]] == [
        "autophysics_on",
        "autophysics_snap",
        "collision_cleaning",
    ]
    # Details a step adds beyond the declared fields still reach the client.
    assert out["steps"][1]["dialog_answered"] == "All Frames"
    # Optional fields the pass did not set are left out, not sent as null.
    assert "warning" not in out and "pass_note" not in out


def test_lint_take(monkeypatch):
    def scall(command, **params):
        return {
            "scene_timing": {"frames": 33, "gravity_per_frame": 1.0889},
            "objects_list": {
                "objects": [{"name": n} for n in ("foot_MainPoint_l", "toe_MainPoint_l")]
            },
            "fulcrum_spans_get": {"spans": {"foot_MainPoint_l": [[0, 12]], "toe_MainPoint_l": []}},
        }[command]

    def sample(names, a, b, step):
        return {n: [[0.0, 94.0 if "pelvis" in n else 10.0, 0.0]] * (b - a + 1) for n in names}

    monkeypatch.setattr(mc, "_scall", scall)
    monkeypatch.setattr(mc, "_sample", sample)
    out = call("lint_take")
    assert out["passed"] is True and out["problems"] == []
    assert out["contacts_read_from_scene"] == {"foot_MainPoint_l": [[0, 12]]}
    assert out["in_place_detected"] is False

    skating = dict.fromkeys(("foot_MainPoint_l",), [[0, 12]])

    def slide(names, a, b, step):
        return {
            n: [
                [0.0, 94.0 if "pelvis" in n else 10.0, 0.0 if "pelvis" in n else 1.0 * f]
                for f in range(b - a + 1)
            ]
            for n in names
        }

    monkeypatch.setattr(mc, "_sample", slide)
    out = call("lint_take", contacts=skating, in_place=False)
    assert out["passed"] is False and out["problems"][0]["why"]
    assert "in_place_detected" not in out and "contacts_read_from_scene" not in out


def test_digest_take_and_compare_digests(monkeypatch, tmp_path):
    from .test_digest import _jump

    tracks, frames = _jump()
    objects = [{"name": n} for n in tracks]
    monkeypatch.setattr(dg, "_scall", lambda command, **p: {"objects": objects})
    monkeypatch.setattr(dg, "_sample", lambda points, a, b, step: {p: tracks[p] for p in points})
    out = call("digest_take", frame_start=0, frame_end=30, out_dir=str(tmp_path))
    assert out["kind"] == "take" and out["frames"] == [0, 30] and out["airborne"]
    assert out["digest_json"].endswith("digest.json") and "per_frame_support" not in out

    same = call("compare_digests", reference_json=out["digest_json"], take_json=out["digest_json"])
    assert same["passed"] is True and all(same["checks"].values())
    assert same["duration_ratio"] == 1.0


@pytest.mark.ledger
def test_take_audit(monkeypatch):
    frames = 5

    def scall(command, **params):
        return {
            "scene_timing": {"frames": frames},
            "objects_list": {"objects": [{"name": n} for n in ("foot_l", "ball_l", "pelvis")]},
            "keys_report": {"key_frames": [0, 2], "layers": []},
        }[command]

    def sample(names, first, last):
        # The foot dips 4 cm under the floor on frames 1-2 and skates while planted.
        return {
            f: {
                n: {"position": [0.0, (-4.0 if n == "foot_l" and f in (1, 2) else 2.0), 3.0 * f]}
                for n in names
            }
            for f in range(first, last + 1)
        }

    monkeypatch.setattr(pt, "_scall", scall)
    monkeypatch.setattr(pass_tools, "_sample", sample)
    monkeypatch.setattr(pt, "scene_key", lambda: "C:/t.casc")
    out = call("take_audit", weapon_joint=None)
    assert out["passed"] is False and out["frames"] == [0, 4]
    kinds = {p["kind"] for p in out["problems"]}
    assert {"floor", "last_frame"} <= kinds
    assert out["floor"]["foot_l"][0][:2] == [1, 2]  # frames stay whole numbers
    assert out["last_frame_keyed"] is False
    assert out["pass_status"]["missing"]["audit"].startswith("the last take_audit found problems")
    # The same call from Python still reads by key.
    direct = pass_tools.take_audit(weapon_joint=None)
    assert direct["passed"] is False and direct.get("floor") and "note" in direct
    assert direct["problems"][0]["kind"] == "floor"


@pytest.mark.ledger
def test_a_reply_that_does_not_fit_says_the_tool_ran_and_keeps_the_reply(monkeypatch):
    # A client refuses structured content that does not fit the schema, so a misfit cannot
    # go out as a result. The error must say the tool ran and carry everything it found.
    monkeypatch.setattr("marionette_mcp.server.current_scene_name", lambda name=None: "C:/t.casc")
    monkeypatch.setattr("marionette_mcp.server.pinned_scene", lambda: None)
    monkeypatch.setattr(
        pass_ledger,
        "status",
        lambda scene: {"scene": scene, "missing": {"audit": None}, "ready": False, "steps": {}},
    )
    with pytest.raises(Exception) as err:  # ToolError from the MCP layer
        asyncio.run(mcp.call_tool("pass_status", {}))
    message = str(err.value)
    assert (
        "do not run it again" in message and "does not fit PassStatus (fields: missing)" in message
    )
    assert '"scene": "C:/t.casc"' in message and '"ready": false' in message

    with pytest.raises(results.ResultShapeError, match="steps_not_run"):
        results.typed(results.PhysicsPassResult, {"steps": [], "keys_after": None})


def test_results_read_by_key_and_dump_to_plain_data():
    step = {"step": "autophysics_snap", "action": "A", "get": "an extra key named like a method"}
    out = results.typed(
        results.PhysicsPassResult,
        {
            "steps": [step],
            "max_change_cm": {},
            "changed": False,
            "keys_after": 2,
            "open_dialogs": [],
            "steps_not_run": [],
            "counts_as_physics_pass": False,
            "warning": None,
        },
    )
    assert out["steps"][0]["get"] == "an extra key named like a method"
    assert out["warning"] is None and "warning" in out  # set to None on purpose: kept
    assert "pass_note" not in out and out.get("pass_note", "x") == "x"
    with pytest.raises(KeyError):
        out["pass_note"]
    plain = out.model_dump()
    assert plain["steps"] == [step] and "pass_note" not in plain
    assert json.loads(json.dumps(plain)) == plain


def test_the_bench_writes_audit_problems_as_plain_data():
    # bench.score() puts the audit's problems into scores.json.
    audit = results.typed(
        results.TakeAuditResult,
        {
            "scene": "s",
            "frames": [0, 4],
            "passed": False,
            "problems": [{"kind": "last_frame", "why": "frame 4 is not keyed"}],
            "floor": {},
            "foot_slides": {},
            "held_jumps": 0,
            "last_frame_keyed": False,
            "pass_status": {"scene": "s", "missing": {}, "ready": True, "steps": {}},
            "note": "n",
        },
    )
    import inspect

    from marionette_mcp import bench

    assert 'audit.model_dump()["problems"]' in inspect.getsource(bench.score)
    assert json.dumps(audit.model_dump()["problems"][:20]) == (
        '[{"kind": "last_frame", "why": "frame 4 is not keyed"}]'
    )
    with pytest.raises(TypeError):
        json.dumps(audit.get("problems", [])[:20])


def test_get_physics_settings_groups_rows(monkeypatch):
    rows = [
        {"group": "AutoPhysics", "label": "Secondary motion", "kind": "check", "value": False},
        {"group": "AutoPhysics", "label": "Secondary alpha", "kind": "slider", "value": 30},
        {"group": "", "label": "Gravity", "kind": "number", "value": -980},
        {"group": "Pins", "label": "Force", "kind": "number", "value": 1},
        {"group": "Pins", "label": "Force", "kind": "number", "value": 2},
    ]
    monkeypatch.setattr(
        pt, "_scall", lambda command, **p: {"panel": "physics", "copies": 1, "rows": list(rows)}
    )
    out = rt.get_physics_settings()
    assert out["settings"]["AutoPhysics"] == {"Secondary motion": False, "Secondary alpha": 30}
    assert out["settings"][""] == {"Gravity": -980} and out["settings"]["Pins"] == {"Force": [1, 2]}
    assert "rows" not in out and out["panel"] == "physics"
    assert list(rt.get_physics_settings(group="autophysics")["settings"]) == ["AutoPhysics"]
    assert rt.get_physics_settings(group="Pins", detail=True)["rows"] == rows[3:]
    with pytest.raises(ValueError, match="AutoPhysics"):
        rt.get_physics_settings(group="nope")


def test_in_app_errors_lead_with_the_real_exception():
    import traceback

    code = "import math\nraise RuntimeError('layer Foot_R holds baked sections')"
    try:
        try:
            eval(code, {})
        except SyntaxError:
            exec(code, {})
    except RuntimeError:
        chained = traceback.format_exc()
    assert chained.index("SyntaxError") < chained.index("RuntimeError")  # the fault as logged
    shown = str(CascadeurScriptError("in-app command failed", chained))
    assert "SyntaxError" not in shown and "During handling" not in shown
    assert shown.rstrip().endswith("RuntimeError: layer Foot_R holds baked sections")

    # A chain that says something real is kept whole.
    try:
        try:
            {}["a"]
        except KeyError:
            raise ValueError("no such layer") from None
    except ValueError:
        plain = traceback.format_exc()
    assert real_traceback(plain) == plain
    try:
        try:
            {}["a"]
        except KeyError:
            raise ValueError("no such layer")  # noqa: B904
    except ValueError:
        real_chain = traceback.format_exc()
    assert real_traceback(real_chain) == real_chain
