"""The tutorial benchmark: task files, transcript stats, scoring helpers and the judge."""

from __future__ import annotations

import json

import pytest

from poppet_mcp import bench


def test_every_shipped_task_loads():
    names = bench.task_paths()
    assert {"walk_cycle", "physics_pipeline", "fulcrum_points"} <= set(names)
    for name in names:
        task = bench.load_task(name)
        assert task["id"] == name
        assert task["camera"] in bench.CAMERAS


def test_todo_fields_are_listed():
    todo = bench.todo_fields(bench.load_task("physics_pipeline"))
    assert "brief" in todo and "reference.result_range_s" in todo


def test_bad_task_is_refused(tmp_path):
    bad = tmp_path / "bad.toml"
    bad.write_text(
        'id = "x"\ntitle = "x"\ntutorial = "u"\nscene = "s"\nframes = [5, 2]\nbrief = "b"\n'
    )
    with pytest.raises(ValueError, match="frames"):
        bench.load_task(str(bad))


def test_agent_prompt_carries_brief_scene_and_reference(tmp_path):
    task = bench.load_task("walk_cycle")
    digest = tmp_path / "digest.json"
    digest.write_text(json.dumps({"chart": "Clip 1.1 s at 30 fps"}), encoding="utf-8")
    source = {"digest_json": str(digest), "sheet": "C:/refs/sheet.png", "clip": "C:/refs/a.mp4"}
    prompt = bench.agent_prompt(task, tmp_path / "scene.casc", source)
    assert "walk cycle" in prompt.lower()
    assert str(tmp_path / "scene.casc") in prompt
    assert "Clip 1.1 s" in prompt and "C:/refs/sheet.png" in prompt
    assert "physics_pass" in prompt and "DONE" in prompt


def test_transcript_stats(tmp_path):
    events = [
        {
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "name": "mcp__cascadeur__cascadeur_guide",
                        "input": {"topic": "autoposing"},
                    },
                    {
                        "type": "tool_use",
                        "name": "mcp__cascadeur__search_cascadeur_api",
                        "input": {},
                    },
                ]
            },
        },
        {
            "type": "user",
            "message": {
                "content": [
                    {"type": "tool_result", "is_error": True, "content": "boom"},
                ]
            },
        },
        {
            "type": "assistant",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "mcp__cascadeur__physics_pass", "input": {}},
                    {"type": "tool_use", "name": "Read", "input": {}},
                ]
            },
        },
        {"type": "result", "result": "All done.\nDONE", "total_cost_usd": 1.25},
    ]
    path = tmp_path / "t.jsonl"
    path.write_text("\n".join(json.dumps(e) for e in events) + "\nnot json\n", encoding="utf-8")
    stats = bench.transcript_stats(path)
    assert stats["tool_calls"] == 4
    assert stats["guides_read"] == ["autoposing"]
    assert stats["api_lookups"] == 1 and stats["tool_errors"] == 1
    assert stats["by_tool"]["physics_pass"] == 1 and stats["by_tool"]["Read"] == 1
    assert stats["finished"] is True and stats["cost_usd"] == 1.25


def test_pops_and_loop_error():
    smooth = {"hand": [[0.0, 0.0, float(i)] for i in range(10)]}
    assert bench.pops(smooth, 30.0, 400.0) == []
    popped = {"hand": [[0.0, 0.0, 0.0]] * 5 + [[0.0, 0.0, 30.0]] + [[0.0, 0.0, 30.0]] * 4}
    assert bench.pops(popped, 30.0, 400.0)
    walk = {
        "pelvis": [[0.0, 100.0, 0.0], [0.0, 101.0, 50.0], [0.0, 100.0, 100.0]],
        "foot": [[10.0, 8.0, 0.0], [10.0, 20.0, 60.0], [10.0, 8.0, 100.0]],
    }
    assert bench.loop_error_cm(walk, "pelvis") == 0.0
    walk["foot"][-1] = [10.0, 8.0, 103.0]
    assert bench.loop_error_cm(walk, "pelvis") == 3.0


def test_matching_frames():
    assert bench.matching_frames([0.0, 0.5, 1.0], [10, 30]) == [10, 20, 30]


def test_side_by_side_sheet(tmp_path):
    from PIL import Image

    paths = []
    for i in range(3):
        p = tmp_path / f"{i}.png"
        Image.new("RGB", (160, 90), (40 * i, 80, 120)).save(p)
        paths.append(p)
    out = bench.side_by_side(
        paths,
        [paths[0], None, paths[2]],
        tmp_path / "sbs.png",
        ["0%", "50%", "100%"],
        cell_width=120,
    )
    img = Image.open(out)
    assert img.size[0] == 360 and img.size[1] > 2 * 67


def test_judge_parsing():
    text = (
        'Here: {"scores": {"arcs": {"tutorial": 5, "ai": 3}, "weight": {"tutorial": 4,'
        ' "ai": 4}}, "biggest_gap": "arcs"}'
    )
    data = bench.parse_judge(text)
    assert data["lines_more_than_1_below_tutorial"] == ["arcs"]
    assert data["judge_passed"] is False
    ok = bench.parse_judge('{"scores": {"arcs": {"tutorial": 5, "ai": 4}}}')
    assert ok["judge_passed"] is True


def test_report_md_lists_checks():
    task = bench.load_task("walk_cycle")
    md = bench.report_md(
        task,
        {
            "hard_checks": {"no_sliding_feet": True, "no_pops": False},
            "reference_match": {"checks": {"supports_agree_80pct": True}, "support_agreement": 0.9},
            "take_chart": "Take 0-32",
            "side_by_side": "C:/runs/sbs.png",
        },
    )
    assert "no sliding feet: pass" in md and "no pops: FAIL" in md
    assert "support agreement = 0.9" in md and "Take 0-32" in md


def test_cli_list(capsys):
    from poppet_mcp.bench import cli

    assert cli.main(["list"]) == 0
    out = capsys.readouterr().out
    assert "walk_cycle" in out and "TODO" in out
