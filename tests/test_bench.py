"""The tutorial benchmark: task files, transcript stats, scoring helpers and the judge."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from marionette_mcp import bench


def test_every_shipped_task_loads():
    names = bench.task_paths()
    assert {"walk_cycle", "physics_pipeline", "fulcrum_points"} <= set(names)
    for name in names:
        task = bench.load_task(name)
        assert task["id"] == name
        assert task["camera"] in bench.CAMERAS


def test_todo_fields_are_listed():
    task = dict(bench.load_task("physics_pipeline"), brief="TODO: watch the tutorial")
    task["reference"] = dict(task["reference"], result_range_s="TODO: [start, end]")
    todo = bench.todo_fields(task)
    assert "brief" in todo and "reference.result_range_s" in todo


def test_shipped_tasks_are_filled_in():
    for name in bench.task_paths():
        task = bench.load_task(name)
        assert bench.todo_fields(task) == [], name
        assert bench.is_loop(task)


def _fake_prepare(monkeypatch, tmp_path):
    from marionette_mcp import digest as dg

    monkeypatch.setenv("MARIONETTE_BENCH_DIR", str(tmp_path))
    calls = {"download": 0, "cuts": []}

    def download(task):
        calls["download"] += 1
        return tmp_path / "tutorial.mp4"

    def cut(video, start, end, out):
        calls["cuts"].append((out.stem, round(start, 2), round(end, 2)))
        return out

    def digest_video(path, frames, out_dir, still_width=480):
        calls["still_width"] = max(still_width, calls.get("still_width", 0))
        # Two peaks a loop; the next pass of a loop cut too long starts later in the stride.
        late = calls.get("next_pass_starts_late", 0) if "next_pass" in str(out_dir) else 0
        energy = [
            1 + math.sin(4 * math.pi * (i + late) / 30) + 0.3 * (i % 30 == 3) for i in range(30)
        ]
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        (Path(out_dir) / "digest.json").write_text(
            json.dumps({"duration_s": 1.0, "motion_energy": energy, "hold_times_s": [0.1, 0.6]})
        )
        return {"digest_json": f"{out_dir}/digest.json", "sheet": f"{out_dir}/sheet.png"}

    monkeypatch.setattr(bench, "download_tutorial", download)
    monkeypatch.setattr(bench, "cut_clip", cut)
    monkeypatch.setattr(dg, "digest_video", digest_video)
    return calls


def test_prepare_downloads_even_before_the_ranges_are_known(monkeypatch, tmp_path):
    calls = _fake_prepare(monkeypatch, tmp_path)
    task = bench.load_task("walk_cycle")
    task["reference"] = dict(task["reference"], result_range_s="TODO: [start, end]")
    out = bench.prepare(task)
    assert calls["download"] == 1 and calls["cuts"] == []
    assert "tutorial" in out and "result" not in out


def test_prepare_cuts_one_pass_of_a_looping_result(monkeypatch, tmp_path):
    calls = _fake_prepare(monkeypatch, tmp_path)
    out = bench.prepare(bench.load_task("walk_cycle"))
    # 942.0-968.9 s of the walk on repeat becomes one pass of the period measured in the
    # video (1.056 s; the task's 32 frames at 30 fps), and the pass after it is the yardstick.
    assert calls["cuts"] == [("result", 942.0, 943.06), ("result_next_pass", 943.06, 944.11)]
    assert out["result"]["cut_s"] == [942.0, 943.056]
    own = out["result"]["tutorial_against_itself"]
    assert own["motion_curve_correlation"] > 0.99 and own["phase_shift_frac"] == 0
    assert "warning" not in out["result"]
    assert calls["still_width"] == 1280  # the judge reads these stills cropped to the figure
    calls["cuts"].clear()
    bench.prepare(bench.load_task("physics_pipeline"))  # already one loop: kept as given
    assert ("result", 1530.4, 1533.4) in calls["cuts"] and ("source", 994.6, 997.5) in calls["cuts"]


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


def _walker(path, x, size=(640, 360)):
    """A grey frame with a static floor line and a small figure at ``x``."""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", size, (90, 90, 90))
    draw = ImageDraw.Draw(img)
    draw.line([(0, 300), (size[0], 300)], fill=(140, 140, 140), width=2)
    draw.rectangle([x, 180, x + 24, 298], fill=(230, 200, 60))
    img.save(path)
    return path


def test_the_judge_reads_the_figure_at_a_size_it_can_see(tmp_path):
    from PIL import Image

    # 24 stills, as the walk has. The figure is 118 px tall in a 640x360 frame and sways
    # 40 px; the floor line never moves.
    stills = [_walker(tmp_path / f"{i:02d}.png", 300 + (i % 5) * 10) for i in range(24)]
    box = bench.motion_box(stills)
    assert box is not None
    assert 0.35 < box[0] < 0.47 and 0.58 < box[2] < 0.65  # around the figure, not the frame
    assert box[3] < 0.9  # the static floor does not stretch the box to the frame's foot

    ai = [*stills[:10], None, *stills[11:]]
    labels = [f"{i / 23:.0%}" for i in range(24)]
    pages = bench.judge_pages(stills, ai, tmp_path / "run", labels)
    assert [p.name for p in pages] == [f"judge_page-0{n}.png" for n in (1, 2, 3, 4)]
    for page in pages:
        w, h = Image.open(page).size
        # No side is over what a vision model sees at full size.
        assert w <= bench.JUDGE_PAGE_PX and h <= 1568
    # The figure fills its cell: far more than the 30 px it had on the one-strip sheet.
    w, h = Image.open(pages[0]).size
    assert (h - 2 * 22) / 2 > 300

    prompt = bench.judge_prompt({"title": "Walk cycle", "brief": "walk"}, pages)
    assert "these 4 images" in prompt and "judge_page-04.png" in prompt
    assert "carries on in the next image" in prompt


def test_a_loop_is_lined_up_on_the_left_heel_strike_when_the_task_marks_it():
    # 49 samples; the left foot comes down at sample 12.
    supports = (
        ["R foot"] * 12 + ["both feet"] * 2 + ["L foot"] * 22 + ["both feet"] + ["R foot"] * 12
    )
    assert bench.left_heel_strike(supports) == 12
    # A loop that starts with the left foot already down: its strike is where it lands again.
    assert bench.left_heel_strike(["L foot"] * 20 + ["R foot"] * 20 + ["L foot"] * 9) == 40
    assert bench.left_heel_strike(["both feet"] * 5) is None

    take = {"per_frame_support": supports}
    marked = {"reference": {"left_heel_strike_frac": 0.5}}
    pairing = bench.loop_pairing(marked, take, motion_shift=0.36)
    # The tutorial's strike at 50% of its loop meets the take's at 12/48 = 25%.
    assert pairing == {
        "shift": 0.75,
        "aligned": True,
        "how": "left heel strike on left heel strike",
    }
    assert bench.matching_frames([(0.5 + pairing["shift"]) % 1.0], [0, 48]) == [12]

    # No mark in the task: the motion-curve shift is used, and called rough.
    rough = bench.loop_pairing({"reference": {}}, take, motion_shift=0.36)
    assert rough["shift"] == 0.36 and rough["aligned"] is False

    task = {"title": "Walk cycle", "brief": "walk"}
    assert "lined up with the tutorial on the left heel strike" in bench.judge_prompt(
        task, [Path("a.png"), Path("b.png")], pairing
    )
    told = bench.judge_prompt(task, [Path("a.png"), Path("b.png")], rough)
    assert "do not compare column by column" in told and "own frame numbers" in told


def test_the_ai_row_carries_its_own_frame_numbers(tmp_path):
    from PIL import Image

    stills = [_walker(tmp_path / f"{i:04d}.png", 300 + i * 12) for i in range(3)]
    pages = bench.judge_pages(
        stills,
        stills,
        tmp_path / "run",
        ["0%", "50%", "100%"],
        ai_labels=["frame 17", "frame 41", "frame 17"],
    )
    labelled = Image.open(pages[0])
    same = bench.judge_pages(stills, stills, tmp_path / "plain", ["0%", "50%", "100%"])
    # The label strip of the AI row differs; the tutorial row's does not.
    w, h = labelled.size
    plain = Image.open(same[0])
    top = (0, 0, w, 22)
    ai_strip = (0, h // 2, w, h // 2 + 22)
    assert labelled.crop(top).tobytes() == plain.crop(top).tobytes()
    assert labelled.crop(ai_strip).tobytes() != plain.crop(ai_strip).tobytes()


def test_stills_that_do_not_move_are_not_cropped(tmp_path):
    stills = [_walker(tmp_path / f"{i}.png", 300) for i in range(3)]
    assert bench.motion_box(stills) is None
    assert bench.motion_box(stills[:1]) is None
    pages = bench.judge_pages(stills, stills, tmp_path / "run", ["0%", "50%", "100%"])
    assert len(pages) == 1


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
    from marionette_mcp.bench import cli

    assert cli.main(["list"]) == 0
    out = capsys.readouterr().out
    assert "walk_cycle" in out and "[ready]" in out


def test_a_run_without_a_scene_still_gets_a_report(monkeypatch, tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    (run / "transcript.jsonl").write_text("", encoding="utf-8")
    monkeypatch.setattr(bench, "cascadeur_sees", lambda path: None)
    out = bench.score(bench.load_task("walk_cycle"), run)
    assert out["hard_passed"] is False and "no run-ai-take.casc" in out["verdict"]
    md = (run / "report.md").read_text(encoding="utf-8")
    assert "Not scored" in md and "MARIONETTE_BENCH_DIR" in md
    assert json.loads((run / "scores.json").read_text(encoding="utf-8"))["verdict"]


def test_a_scene_cascadeur_cannot_see_is_refused_before_the_agent_runs(monkeypatch, tmp_path):
    sample = tmp_path / "Cascy.casc"
    sample.write_text("scene", encoding="utf-8")
    monkeypatch.setattr(bench, "find_scene", lambda spec: sample)
    monkeypatch.setattr(bench, "cascadeur_sees", lambda path: False)
    with pytest.raises(RuntimeError, match="MARIONETTE_BENCH_DIR"):
        bench.run_agent(bench.load_task("walk_cycle"), tmp_path / "run")


def test_in_place_walk_slides_only_when_the_glide_is_uneven():
    from tests.test_digest import _treadmill

    frames = list(range(48))
    steady, belt = bench.foot_slides(_treadmill(), frames, 1.0, in_place=True)
    assert steady == {} and belt == [0.0, -2.5]

    uneven = _treadmill(stance_speed=lambda t: 2.0 if t < 12 else 3.0)
    slides, _ = bench.foot_slides(uneven, frames, 1.0, in_place=True)
    assert set(slides) == {"foot_MainPoint_l", "foot_MainPoint_r"}
    assert slides["foot_MainPoint_l"][0]["slide_cm"] > 3.0


def test_in_place_slides_are_read_at_the_heel_and_ball_when_the_rig_has_them():
    # Live (take E17): the sliding check read the ankles with a belt of 3.4 cm a frame and
    # found 11 cm of "slide" on a walk whose heel rode the floor within 0.12 cm; the belt
    # under a flat foot was 4.3.
    from tests.test_digest import _rolling_walk

    frames = list(range(32))
    rolling, belt = bench.foot_slides(
        _rolling_walk(ankle_on_the_belt=False), frames, 1.0, in_place=True
    )
    assert rolling == {} and belt == [0.0, -4.0]

    skating, belt = bench.foot_slides(
        _rolling_walk(ankle_on_the_belt=True), frames, 1.0, in_place=True
    )
    assert belt == [0.0, -4.0]
    assert skating and all(p.startswith(("toe_", "foot_Self0Point")) for p in skating)
    assert max(s["slide_cm"] for spans in skating.values() for s in spans) > 3


def test_a_held_then_snapped_stance_foot_fails_the_sliding_check():
    # Live: this take (5 keys filled by Cascadeur's AI in-between) passed the sliding check
    # with a measured glide of 0, because its stance foot is held for eight frames at a
    # time and its toes pivot in place. It slides 21 cm against its own steady glide.
    from tests.test_digest import _live_walks

    walks, frames = _live_walks(), list(range(49))
    slides, belt = bench.foot_slides(walks["ai_inbetween_5keys"], frames, 1.0, in_place=True)
    assert belt == [-0.02, -2.58]
    assert slides["foot_MainPoint_l"][0]["slide_cm"] > 20 and "foot_MainPoint_r" in slides

    even, _ = bench.foot_slides(walks["bezier_11keys"], frames, 1.0, in_place=True)
    held, _ = bench.foot_slides(walks["ai_inbetween_9keys"], frames, 1.0, in_place=True)
    # Bezier keys glide evenly (3 cm of ease-in at heel strike), the AI in-between does not.
    assert even["foot_MainPoint_l"][0]["slide_cm"] < 3.5
    assert held["foot_MainPoint_l"][0]["slide_cm"] > 13


def test_the_agent_is_sealed_to_the_mcp(monkeypatch, tmp_path):
    sample = tmp_path / "Cascy.casc"
    sample.write_text("scene", encoding="utf-8")
    monkeypatch.setenv("MARIONETTE_BENCH_DIR", str(tmp_path / "home"))
    monkeypatch.setattr(bench, "find_scene", lambda spec: sample)
    monkeypatch.setattr(bench, "cascadeur_sees", lambda path: True)
    monkeypatch.setattr(bench.shutil, "which", lambda name: "claude")
    seen = {}

    def run(cmd, **kwargs):
        seen["cmd"] = cmd
        return type("Proc", (), {"returncode": 0, "stderr": ""})()

    monkeypatch.setattr(bench.subprocess, "run", run)
    bench.run_agent(bench.load_task("walk_cycle"), tmp_path / "run")
    cmd = seen["cmd"]
    allowed = cmd[cmd.index("--allowedTools") + 1 : cmd.index("--disallowedTools")]
    assert allowed == ["mcp__cascadeur", "Read"]
    blocked = cmd[cmd.index("--disallowedTools") + 1 : cmd.index("--max-turns")]
    assert {"Bash", "PowerShell", "Grep", "Skill"} <= set(blocked)


def test_runs_and_their_scenes_are_named_for_what_they_are(monkeypatch, tmp_path):
    import time

    monkeypatch.setenv("MARIONETTE_BENCH_DIR", str(tmp_path))
    task = bench.load_task("walk_cycle")
    first = bench.new_run_dir(task["id"])
    assert first.parent == tmp_path / "runs" / time.strftime("%Y-%m-%d")
    assert first.name.startswith("walk_cycle-")
    first.mkdir(parents=True)
    assert bench.new_run_dir(task["id"]) != first  # a second run in the same minute
    # Live: every run's scene was walk_cycle-ai-take.casc, and two open at once sent a
    # sealed run's tools to the wrong tab. The scene carries its run's name.
    assert bench.run_scene(task, first).name == f"{first.name}-ai-take.casc"
    (first / "scene.casc").write_text("old run")
    assert bench.run_scene(task, first).name == "scene.casc"  # runs made before the rename
    (first / "walk_cycle-ai-take.casc").write_text("run from before this change")
    assert bench.run_scene(task, first).name == "walk_cycle-ai-take.casc"
    copied = tmp_path / "judge-walk-E13"
    copied.mkdir()
    (copied / "walk_cycle-0452-ai-take.casc").write_text("a copied run keeps its file")
    assert bench.run_scene(task, copied).name == "walk_cycle-0452-ai-take.casc"


def test_cli_prints_a_report_on_a_cp1252_console(monkeypatch):
    """Sparkline characters in the report crashed the run before the judge on Windows."""
    import io

    from marionette_mcp.bench import cli

    raw = io.BytesIO()
    console = io.TextIOWrapper(raw, encoding="cp1252")
    monkeypatch.setattr(cli.sys, "stdout", console)
    cli._utf8_console()
    print("Motion  ▁▂▃▅▇", file=console)
    console.flush()
    assert "▁▂▃▅▇" in raw.getvalue().decode("utf-8")


def test_the_size_of_a_walk_is_measured_not_guessed_from_stills():
    # Live: a judge reading 400 px figures called a 7.7 cm hip bob "flat". The numbers a
    # still can't show are measured, and set beside the tutorial's where the task has them.
    from tests.test_digest import _live_walks

    walk = dict(_live_walks()["bezier_11keys"])
    walk["pelvis_MainPoint"] = [[0.0, 89.0 + 7.7 * (f % 24 == 12), 0.0] for f in range(49)]
    got = bench.gait_measures(walk, "pelvis_MainPoint")
    assert got == {
        "stride_cm": 67.5,
        "swing_lift_cm": 10.6,
        "step_mismatch_cm": 1.6,
        "hip_bob_cm": 7.7,
    }
    # The AI in-between's two steps really do differ; mirrored Bezier keys do not.
    uneven = bench.gait_measures(_live_walks()["ai_inbetween_5keys"], None)
    assert uneven["step_mismatch_cm"] == 13.7
    assert bench.gait_measures({}, None) == {}

    task = {"reference": {"gait": {"stride_cm": 90.0}}}
    rows = bench.gait_against_tutorial(task, got)
    assert rows["stride_cm"] == {"ai": 67.5, "tutorial": 90.0, "share": 0.75}
    assert rows["hip_bob_cm"] == {"ai": 7.7}

    scores = {
        "gait": rows,
        "foot_slides": {"foot_MainPoint_l": [{"span": [1, 18], "slide_cm": 1.94}]},
        "in_place_glide_cm_per_frame": [0.0, -2.87],
        "hard_checks": {"loop_closes": True},
    }
    facts = bench.judge_facts(scores)
    assert facts[0] == (
        "the ankles are at most 67.5 cm apart along the floor "
        "(the tutorial, read off its stills: about 90 cm)"
    )
    assert "the hips rise and fall 7.7 cm" in facts
    assert "a planted foot slips at most 1.94 cm against the steady glide" in facts
    assert facts[-1] == "the last frame matches the first"
    # Live (E13): a 0.94 cm slip under the 1 cm bar lists no slide, and the judge was told
    # "at most 0 cm". The measured slip goes in.
    under = bench.judge_facts(
        {"foot_slides": {}, "worst_slip_cm": 0.94, "in_place_glide_cm_per_frame": [0.0, -2.3]}
    )
    assert under == ["a planted foot slips at most 0.94 cm against the steady glide"]
    # Live: the judge called exact mirror keys "asymmetric steps" (near leg against far leg
    # in a three-quarter view).
    assert any("mirror images of each other to within 1.6 cm" in f for f in facts)
    told = bench.judge_facts({"gait": bench.gait_against_tutorial({}, uneven)})
    assert "the left and right steps differ by up to 13.7 cm" in told
    prompt = bench.judge_prompt({"title": "Walk", "brief": "walk"}, Path("a.png"), None, facts)
    assert "Measured on the AI take" in prompt and "rise and fall 7.7 cm" in prompt
    assert "Measured on the AI take" not in bench.judge_prompt(
        {"title": "Walk", "brief": "walk"}, Path("a.png")
    )
    report = bench.report_md({"title": "Walk", "tutorial": "x"}, {"hard_checks": {}, "gait": rows})
    assert "- stride: 67.5 cm (tutorial about 90, so 75% of it)" in report
    assert "- hip bob: 7.7 cm" in report


def _read(arcs, weight, gap):
    return json.dumps(
        {
            "scores": {
                "arcs": {"tutorial": 5, "ai": arcs, "why": f"arcs {arcs}"},
                "weight": {"tutorial": 4, "ai": weight, "why": f"weight {weight}"},
            },
            "biggest_gap": gap,
        }
    )


def test_the_judge_reads_three_times_and_keeps_the_middle(monkeypatch, tmp_path):
    # Live: one take scored 14 and 18 on two reads. One read is not a measurement.
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "judge_page-01.png").write_bytes(b"png")
    (run_dir / "scores.json").write_text(
        json.dumps({"pairing": {"aligned": True}, "gait": {"hip_bob_cm": {"ai": 7.7}}})
    )
    answers = iter([_read(2, 2, "low"), _read(4, 3, "high"), _read(3, 3, "middle")])
    prompts = []

    def run(cmd, **kwargs):
        prompts.append(cmd[2])
        return type("Proc", (), {"stdout": next(answers)})()

    monkeypatch.setattr(bench.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(bench.subprocess, "run", run)
    data = bench.judge({"title": "Walk", "brief": "walk"}, run_dir)
    assert len(prompts) == 3 and "rise and fall 7.7 cm" in prompts[0]
    assert data["scores"]["arcs"] == {"tutorial": 5, "ai": 3, "why": "arcs 3"}
    assert data["scores"]["weight"]["ai"] == 3
    assert data["ai_total"] == 6 and data["tutorial_total"] == 9
    assert data["totals"]["ai"] == [4, 7, 6] and data["ai_spread"] == 3
    assert data["biggest_gap"] == "middle"
    assert data["lines_more_than_1_below_tutorial"] == ["arcs"]
    assert data["facts_given"] == ["the hips rise and fall 7.7 cm"]
    saved = json.loads((run_dir / "judge.json").read_text())
    assert len(saved["every_read"]) == 3 and saved["reads"] == 3
    # Scores are only comparable under the same prompt: the version travels with them.
    assert saved["judge_version"] == bench.JUDGE_VERSION


def test_the_walk_task_carries_the_tutorials_own_size():
    task = bench.load_task("walk_cycle")
    # Read off the one-cycle cut; the earlier 0.209 came from a cut that held three steps.
    assert task["reference"]["left_heel_strike_frac"] == 0.33
    # The tutorial's own size, measured from its stills: smaller than our first takes.
    assert task["reference"]["gait"] == {"stride_cm": 62, "hip_bob_cm": 2.6}
    rows = bench.gait_against_tutorial(task, {"stride_cm": 62.8, "hip_bob_cm": 2.8})
    assert rows["stride_cm"]["share"] == 1.01 and rows["hip_bob_cm"]["share"] == 1.08


def test_the_blind_judge_is_not_told_which_row_is_the_tutorial(monkeypatch, tmp_path):
    # The named judge is told "the top row was made by a professional, the bottom by an
    # AI", and eight different walks all scored 20 to 21 against the tutorial's 28. This
    # control shows the same stills as rows A and B, the AI on top in every second read.
    from PIL import Image

    run_dir = tmp_path / "run"
    run_dir.mkdir()
    stills = [_walker(tmp_path / f"{i:02d}.png", 300 + i * 10) for i in range(3)]
    (run_dir / "judge_page-01.png").write_bytes(b"named judge's page")
    (run_dir / "scores.json").write_text(
        json.dumps(
            {
                "pairing": {"aligned": True},
                "gait": {
                    "stride_cm": {"ai": 62.13, "tutorial": 62.0, "share": 1.0},
                    "hip_bob_cm": {"ai": 2.9, "tutorial": 2.6},
                    "swing_lift_cm": {"ai": 21.6},
                },
                "worst_slip_cm": 0.77,
                "judge_inputs": {
                    "ref_stills": [str(p) for p in stills],
                    "ai_stills": [str(stills[0]), None, str(stills[2])],
                },
            }
        )
    )

    def answer(a, b, hand_made):
        scores = {"arcs": {"a": a, "b": b, "why": "col 2"}, "weight": {"a": a, "b": b}}
        return json.dumps({"scores": scores, "better_row": "A", "hand_made": hand_made})

    # The judge always prefers the top row, whoever is in it.
    answers = iter([answer(4, 3, "A, clean arcs"), answer(4, 3, "A"), answer(5, 3, "can't tell")])
    prompts = []

    def run(cmd, **kwargs):
        prompts.append(cmd[2])
        return type("Proc", (), {"stdout": next(answers, answer(4, 2, "both"))})()

    monkeypatch.setattr(bench.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(bench.subprocess, "run", run)
    data = bench.judge_blind({"title": "Walk", "brief": "walk"}, run_dir, repeats=4)

    assert len(prompts) == 4
    for prompt in prompts:
        # (the test's own folder name says "tutorial"; a run folder does not)
        lowered = prompt.replace(str(run_dir), "RUN").lower()
        assert "tutorial" not in lowered and "the ai" not in lowered and '"ai"' not in lowered
        assert "row A" in prompt and "top row is A" in prompt
        # nothing that was only measured inside Cascadeur
        assert "slip" not in lowered and "21.6" not in prompt
    # each row's own size, worded the same way; read 0 has the tutorial on top
    assert "row A (the stills are too small to show it): the ankles are at most 62 cm" in prompts[0]
    # ... to the same precision: "62" beside "62.1" says which row was measured in the scene
    assert "row B (the stills are too small to show it): the ankles are at most 62 cm" in prompts[0]
    assert "rise and fall 2.6 cm; " not in prompts[0] and "rise and fall 2.6 cm." in prompts[0]
    assert "rise and fall 2.9 cm." in prompts[0] and "62.1" not in prompts[0]
    assert "judge_blind-order1-01.png" in prompts[0]
    assert "judge_blind-order2-01.png" in prompts[1]
    # A and B are turned back into tutorial and ai, per read
    reads = data["every_read"]
    assert [r["ai_row"] for r in reads] == ["B", "A", "B", "A"]
    assert reads[0]["scores"]["arcs"]["tutorial"] == 4 and reads[0]["scores"]["arcs"]["ai"] == 3
    assert reads[1]["scores"]["arcs"]["tutorial"] == 3 and reads[1]["scores"]["arcs"]["ai"] == 4
    assert data["totals"] == {"tutorial": [8, 6, 10, 4], "ai": [6, 8, 6, 8]}
    assert data["better"] == ["tutorial", "ai", "tutorial", "ai"]  # it followed the row
    assert data["called_hand_made"] == ["tutorial", "ai", "can't tell", "both"]
    assert data["judge_version"] == f"blind-{bench.BLIND_JUDGE_VERSION}"
    # the gap is taken inside each read: reads differ more than rows do
    assert data["gap_per_read"] == [2, -2, 4, -4] and data["mean_gap"] == 0
    # ... and that judge only ever followed the top row: all position, no content
    assert data["content_gap"] == 0 and data["row_position_points"] == -3
    assert data["verdict"].startswith("level (the row position moves the score more, by 3")
    assert data["better_was_bottom_row"] == 0
    assert json.loads((run_dir / "judge_blind.json").read_text())["reads"] == 4
    # the named judge's page and verdict are left alone; the pages differ by who is on top
    assert (run_dir / "judge_page-01.png").read_bytes() == b"named judge's page"
    assert not (run_dir / "judge.json").exists()
    top = Image.open(run_dir / "judge_blind-order1-01.png")
    swapped = Image.open(run_dir / "judge_blind-order2-01.png")
    assert top.size == swapped.size and top.tobytes() != swapped.tobytes()

    (run_dir / "scores.json").write_text("{}")
    with pytest.raises(FileNotFoundError, match="run score again"):
        bench.judge_blind({"title": "Walk", "brief": "walk"}, run_dir)


def test_the_row_position_is_split_from_the_motion():
    # E19 live on Opus: the bottom row won every read
    e19 = bench.split_row_position([-3, 3, -4, 6], ["B", "A", "B", "A"])
    assert e19["content_gap"] == 0.5 and e19["row_position_points"] == 4
    assert e19["verdict"].startswith("level (the row position")
    ahead = bench.split_row_position([5, 6, 4, 7], ["B", "A", "B", "A"])
    assert ahead["verdict"] == "tutorial ahead" and ahead["content_gap"] == 5.5
    assert bench.split_row_position([1, 2], ["B", "B"])["verdict"] == "one order only"


def test_cli_judges_blind_unless_asked_for_the_named_judge(monkeypatch, tmp_path, capsys):
    from marionette_mcp.bench import cli

    seen = []
    monkeypatch.setattr(
        bench,
        "judge_blind",
        lambda task, run_dir, model, reads: seen.append(("blind", reads)) or {},
    )
    monkeypatch.setattr(
        bench, "judge", lambda task, run_dir, model, reads: seen.append(("named", reads)) or {}
    )
    run = ["judge", "walk_cycle", "--run-dir", str(tmp_path)]
    assert cli.main(run) == 0 and cli.main([*run, "--blind"]) == 0
    assert cli.main([*run, "--named"]) == 0
    # an even number of blind reads, so each row is on top as often as the other
    assert seen == [("blind", 4), ("blind", 4), ("named", 3)]


def test_only_walks_are_measured_as_a_gait():
    # A weight shift loops too, and its "stride" against the walk tutorial meant nothing.
    assert bench.is_walk(bench.load_task("walk_cycle"))
    assert not bench.is_walk(bench.load_task("fulcrum_points"))
    assert bench.is_loop(bench.load_task("fulcrum_points"))


def test_transcript_stats_lists_files_read_that_are_not_pictures(tmp_path):
    # Read is allowed so the agent can look at its renders. Live, the sealed agent also
    # read a Cascadeur primer from the user's own skills folder in every run.
    primer = "C:/Users/x/.agents/skills/learn-the-tool/primers/cascadeur.md"
    reads = [primer, "C:/runs/walk/render/sheet.PNG", "C:/runs/walk/frame_0001.jpg", primer]
    events = [
        {
            "type": "assistant",
            "message": {
                "content": [
                    {"type": "tool_use", "name": "Read", "input": {"file_path": f}} for f in reads
                ]
            },
        }
    ]
    path = tmp_path / "transcript.jsonl"
    path.write_text("\n".join(json.dumps(e) for e in events))
    stats = bench.transcript_stats(path)
    assert stats["other_files_read"] == [primer]
    assert stats["by_tool"]["Read"] == 4


def test_the_blind_judge_refuses_a_reference_that_is_a_screen_capture(tmp_path):
    # fulcrum_points' tutorial shows the example inside Cascadeur's window. The first blind
    # run cropped to the mouse cursor and scored the tutorial 1 on every line.
    task = bench.load_task("fulcrum_points")
    assert task["reference"]["not_judged"]
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "scores.json").write_text(
        json.dumps({"judge_inputs": {"ref_stills": ["a.png"], "ai_stills": ["b.png"]}})
    )
    with pytest.raises(ValueError, match="not judged against its tutorial"):
        bench.judge_blind(task, run_dir)


def test_cli_does_not_judge_a_task_marked_not_judged(monkeypatch, tmp_path, capsys):
    from marionette_mcp.bench import cli

    def boom(*a, **k):
        raise AssertionError("no judge may run for this task")

    monkeypatch.setattr(bench, "judge", boom)
    monkeypatch.setattr(bench, "judge_blind", boom)
    assert cli.main(["judge", "fulcrum_points", "--run-dir", str(tmp_path)]) == 0
    assert "screen capture" in json.loads(capsys.readouterr().out)["not_judged"]
    assert cli.main(["judge", "fulcrum_points", "--named", "--run-dir", str(tmp_path)]) == 0


def test_one_pass_of_a_loop_does_not_count_its_repeated_last_frame():
    # Frame 32 repeats frame 0. Counting it gave 49 frames for 0-48, and that 1.633 s cut
    # of a 32-frame walk held three steps where every take held two.
    assert bench.one_loop_s({"frames": [0, 48], "reference": {}}) == 1.6
    assert bench.one_loop_s({"frames": [0, 30], "checks": {"fps": 60}}) == 0.5
    assert bench.one_loop_s(bench.load_task("walk_cycle")) == 1.056  # measured in the video
    assert bench.load_task("walk_cycle")["frames"] == [0, 32]


def test_prepare_warns_when_the_cut_is_not_one_loop(monkeypatch, tmp_path):
    calls = _fake_prepare(monkeypatch, tmp_path)
    calls["next_pass_starts_late"] = 5  # a third of the 15-sample stride
    out = bench.prepare(bench.load_task("walk_cycle"))
    assert out["result"]["tutorial_against_itself"]["phase_shift_frac"] not in (0, 0.5)
    assert "probably not one loop" in out["result"]["warning"]


def test_the_match_is_held_to_what_the_tutorial_manages_against_itself():
    match = {
        "motion_curve_correlation": 0.78,
        "key_pose_max_offset_frames": 3.4,
        "checks": {"motion_curve_corr_0.7": True, "key_poses_within_2_frames": False},
    }
    assert bench.against_the_yardstick(match, None) is match
    # Live: the walk tutorial's next pass landed 3.0 frames from its first.
    own = {"motion_curve_correlation": 0.898, "key_pose_max_offset_frames": 3.0, "checks": {}}
    held = bench.against_the_yardstick(match, own)
    assert held["checks"] == {"motion_curve_corr_0.7": True, "key_poses_within_4_frames": True}
    assert held["tutorial_against_itself"]["key_pose_max_offset_frames"] == 3.0
    assert match["checks"]["key_poses_within_2_frames"] is False  # the input is left alone
    # A tutorial that only matches itself at 0.72 cannot ask a take for 0.7.
    low = bench.against_the_yardstick(match, dict(own, motion_curve_correlation=0.72))
    assert low["checks"]["motion_curve_corr_0.62"] is True
    far = bench.against_the_yardstick(dict(match, key_pose_max_offset_frames=4.5), own)
    assert far["checks"]["key_poses_within_4_frames"] is False


def test_the_yardstick_is_the_next_pass_lined_up_by_its_cut(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "refs_dir", lambda task: tmp_path)
    curve = [math.sin(6.283 * i / 40) ** 2 + 0.1 * (i % 7) for i in range(40)]
    first = {"duration_s": 1.0, "motion_energy": curve, "hold_times_s": [0.0, 0.5, 0.95]}
    (tmp_path / "first.json").write_text(json.dumps(first))
    (tmp_path / "result_next_pass").mkdir()
    (tmp_path / "result_next_pass" / "digest.json").write_text(
        json.dumps(dict(first, hold_times_s=[0.0, 0.45, 1.0]))
    )
    own = bench.yardstick({"id": "t"}, {"digest_json": str(tmp_path / "first.json")})
    assert own["phase_shift_frac"] == 0.0 and own["motion_curve_correlation"] > 0.99
    # seam poses counted once: 0.95 and 0.0 / 1.0, and the middle pose 0.05 of the loop off
    assert len(own["key_pose_offsets_frames"]) == 2
    stored = {"motion_curve_correlation": 0.5}
    assert (
        bench.yardstick({"id": "t"}, {"digest_json": "", "tutorial_against_itself": stored})
        == stored
    )


def test_a_render_with_frames_of_another_size_is_rendered_again(tmp_path):
    # Live E21: frames 0-6 came out 640x480 in a render of 1280x720 frames.
    from PIL import Image

    calls = []

    def render(glitch_frames):
        def go():
            calls.append(1)
            for f in range(10):
                small = f in glitch_frames and len(calls) == 1
                Image.new("RGB", (640, 480) if small else (1280, 720)).save(
                    tmp_path / f"{f:04d}.png"
                )

        return go

    bench.render_whole(render(range(7)), tmp_path)
    assert len(calls) == 2 and bench.odd_sized_frames(tmp_path) == []

    def always_odd():
        Image.new("RGB", (640, 480)).save(tmp_path / "0003.png")

    with pytest.raises(RuntimeError, match=r"frames \[3\]"):
        bench.render_whole(always_odd, tmp_path)
