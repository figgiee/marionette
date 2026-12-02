"""The tutorial benchmark: can the AI, through this MCP, match what people get by hand?

Each task is one of Cascadeur's official tutorials. A human animator's result (the
tutorial's final playback) is the bar. A run:

1. ``prepare``: download the tutorial video once, cut the clip the tutorial animates from
   (``source``) and its finished result (``result``), and digest both.
2. ``run``: copy the task's scene, give a headless Claude the brief, the source digest and
   this MCP server, and record the transcript.
3. ``score``: on the AI's scene, run the hard checks (floor, sliding feet, held STEP jumps,
   pops, a full physics pass), digest the take and compare it with the human result, render
   it from the task's camera and put it under the tutorial's frames in one sheet.
4. ``judge`` (optional): a vision pass scores the sheet with the rubric, AI row against the
   tutorial row. Brandon's blind A/B on a few runs keeps the judge honest.

Everything a run makes lands in ``<bench home>/runs/<task>-<time>/``: ``report.md``,
``scores.json``, ``side_by_side.png``, ``transcript.jsonl``. Nothing here edits a scene
other than the run's own copy.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from typing import Any

TASKS_DIR = Path(__file__).with_name("tasks")
RUBRIC = Path(__file__).with_name("rubric.md")
REQUIRED_KEYS = ("id", "title", "tutorial", "scene", "frames", "brief")
CAMERAS = {"side_left", "side_right", "three_quarter", "front", "back", "game_topdown"}

# ----------------------------------------------------------------------------
# Tasks
# ----------------------------------------------------------------------------


def task_paths() -> dict[str, Path]:
    return {p.stem: p for p in sorted(TASKS_DIR.glob("*.toml"))}


def load_task(name_or_path: str) -> dict[str, Any]:
    """A task by id (``walk_cycle``) or path, checked for the fields a run needs."""
    path = Path(name_or_path)
    if not path.exists():
        path = task_paths().get(name_or_path, path)
    if not path.exists():
        raise FileNotFoundError(
            f"no task {name_or_path!r}; tasks: {', '.join(task_paths()) or 'none'}"
        )
    task = tomllib.loads(path.read_text(encoding="utf-8"))
    missing = [k for k in REQUIRED_KEYS if k not in task]
    if missing:
        raise ValueError(f"{path.name} is missing {missing}")
    a, b = task["frames"]
    if not (isinstance(a, int) and isinstance(b, int) and b > a >= 0):
        raise ValueError(f"{path.name}: frames must be [first, last] with last > first")
    camera = task.get("camera", "side_right")
    if camera not in CAMERAS:
        raise ValueError(f"{path.name}: camera {camera!r} is not one of {sorted(CAMERAS)}")
    task.setdefault("camera", camera)
    task.setdefault("reference", {})
    task.setdefault("checks", {})
    task["_path"] = str(path)
    return task


def todo_fields(task: dict[str, Any]) -> list[str]:
    """Fields still marked TODO (filled in once someone has watched the tutorial)."""
    out = []

    def walk(prefix: str, value: Any) -> None:
        if isinstance(value, dict):
            for k, v in value.items():
                walk(f"{prefix}.{k}" if prefix else k, v)
        elif isinstance(value, str) and "TODO" in value:
            out.append(prefix)

    walk("", {k: v for k, v in task.items() if not k.startswith("_")})
    return out


def bench_home() -> Path:
    env = os.environ.get("POPPET_BENCH_DIR")
    if env:
        return Path(env)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "poppet" / "bench"


def find_scene(spec: str) -> Path:
    """The task's scene: an absolute path, or a path inside the Cascadeur install."""
    path = Path(spec)
    if path.is_absolute():
        return path
    from poppet_mcp.knowledge import find_install

    install = find_install()
    if install is None:
        raise FileNotFoundError("Cascadeur install not found; set CASCADEUR_DIR")
    for base in (install, install / "resources"):
        if (base / spec).exists():
            return base / spec
    hits = list(install.rglob(Path(spec).name))
    if hits:
        return hits[0]
    raise FileNotFoundError(f"{spec} not found under {install}")


# ----------------------------------------------------------------------------
# Prepare: the tutorial's clips and their digests
# ----------------------------------------------------------------------------


def _ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise RuntimeError("ffmpeg is not on PATH")
    return exe


def refs_dir(task: dict[str, Any]) -> Path:
    return bench_home() / "refs" / task["id"]


def download_tutorial(task: dict[str, Any]) -> Path:
    """The tutorial video, downloaded once with yt-dlp (kept for Brandon's own reference)."""
    out = refs_dir(task) / "tutorial.mp4"
    if out.exists():
        return out
    url = task.get("video")
    if not url or "TODO" in url:
        raise ValueError(f"{task['id']}: no tutorial video URL")
    ytdlp = shutil.which("yt-dlp")
    cmd = [ytdlp] if ytdlp else [sys.executable, "-m", "yt_dlp"]
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [*cmd, "-f", "mp4/bestvideo[ext=mp4]+bestaudio/best", "-o", str(out), url], check=True
    )
    return out


def cut_clip(video: Path, start_s: float, end_s: float, out: Path) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            _ffmpeg(),
            "-v",
            "error",
            "-y",
            "-ss",
            f"{start_s:.3f}",
            "-to",
            f"{end_s:.3f}",
            "-i",
            str(video),
            "-an",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(out),
        ],
        check=True,
        capture_output=True,
    )
    return out


def is_loop(task: dict[str, Any]) -> bool:
    """The tutorial plays its result on repeat (``[reference] loops = true``)."""
    return bool(task.get("reference", {}).get("loops"))


def one_loop_s(task: dict[str, Any]) -> float:
    """How long one pass of the task's frames plays, at the task's frame rate."""
    a, b = task["frames"]
    fps = float(task.get("checks", {}).get("fps", 30.0))
    return (b - a + 1) / fps


def prepare(task: dict[str, Any], frames: int = 24) -> dict[str, Any]:
    """Download the tutorial, then cut the tutorial's source and result clips and digest each.

    The video downloads as soon as the task has its URL, so someone can watch it to fill
    in the ranges. For a task whose result ``loops``, a result range longer than one pass
    is cut down to one pass from its start; the comparison lines the phase up later.
    """
    from poppet_mcp import digest as dg

    ref = task["reference"]
    out: dict[str, Any] = {}
    url = task.get("video") or ""
    video = download_tutorial(task) if url and "TODO" not in url else None
    if video:
        out["tutorial"] = str(video)
    for kind in ("source", "result"):
        rng = ref.get(f"{kind}_range_s")
        clip = ref.get(f"{kind}_clip")
        if clip:
            path = Path(clip)
        elif rng and not isinstance(rng, str):
            if video is None:
                raise ValueError(f"{task['id']}: {kind}_range_s is set but there is no video URL")
            start, end = float(rng[0]), float(rng[1])
            if kind == "result" and is_loop(task) and end - start > 1.5 * one_loop_s(task):
                end = start + one_loop_s(task)
            path = cut_clip(video, start, end, refs_dir(task) / f"{kind}.mp4")
        else:
            continue
        d = dg.digest_video(str(path), frames=frames, out_dir=str(refs_dir(task) / kind))
        out[kind] = {"clip": str(path), "digest_json": d["digest_json"], "sheet": d["sheet"]}
        if rng and not isinstance(rng, str):
            out[kind]["cut_s"] = [round(start, 2), round(end, 2)]
    (refs_dir(task)).mkdir(parents=True, exist_ok=True)
    (refs_dir(task) / "prepared.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out


def prepared(task: dict[str, Any]) -> dict[str, Any]:
    path = refs_dir(task) / "prepared.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


# ----------------------------------------------------------------------------
# Run: a headless Claude with this MCP
# ----------------------------------------------------------------------------


def agent_prompt(task: dict[str, Any], scene: Path, source: dict[str, Any] | None) -> str:
    a, b = task["frames"]
    parts = [
        f"You are animating in Cascadeur through the cascadeur MCP server. Task: {task['title']}.",
        "",
        task["brief"].strip(),
        "",
        f"Work only in this scene: {scene}. Load it with load_scene, pin it with use_scene, "
        f"and animate frames {a}-{b}. Save with save_scene() and no arguments, so this file "
        "keeps its name: the run is scored from this file, and a save under another name "
        "leaves it behind.",
        "Read the server instructions and the cascadeur_guide topics you need before acting.",
    ]
    if source:
        chart = json.loads(Path(source["digest_json"]).read_text(encoding="utf-8"))["chart"]
        parts += [
            "",
            "The reference to animate from is digested here. Look at the sheet (Read the "
            f"image) and read the chart before planning: sheet {source['sheet']}",
            chart,
            f"The clip itself: {source['clip']}",
        ]
    parts += [
        "",
        "Finish with a full physics_pass over the whole clip, take_audit, and a render "
        "you have looked at. End your last message with a line 'DONE' and one paragraph "
        "on what you did and what you would improve.",
    ]
    return "\n".join(parts)


def mcp_config(run_dir: Path) -> Path:
    cfg = {
        "mcpServers": {
            "cascadeur": {
                "command": sys.executable,
                "args": ["-c", "from poppet_mcp.server import main; main()"],
                "env": {
                    "POPPET_AUTOSAVE_DIR": str(run_dir / "autosave"),
                    "POPPET_LEDGER": str(run_dir / "pass-ledger.json"),
                },
            }
        }
    }
    path = run_dir / "mcp.json"
    path.write_text(json.dumps(cfg, indent=1), encoding="utf-8")
    return path


SEALED_TOOLS = (
    "Bash",
    "PowerShell",
    "Grep",
    "Glob",
    "Edit",
    "Write",
    "NotebookEdit",
    "WebFetch",
    "WebSearch",
    "Skill",
    "Task",
    "Agent",
)

_EXISTS_CODE = "import os\nresult = os.path.exists({path!r})\n"

SANDBOX_HINT = (
    "Cascadeur can't see {path}. A sandboxed shell can redirect writes under "
    "%LOCALAPPDATA%, so the file exists only in that shell's view. Set POPPET_BENCH_DIR to "
    "a folder both can see (for example under %TEMP%) and run prepare again."
)


def cascadeur_sees(path: Path) -> bool | None:
    """Whether Cascadeur's own process can see ``path`` (None when it can't be asked)."""
    from poppet_mcp import server as srv

    try:
        out = srv._connection().request("exec_csc", {"code": _EXISTS_CODE.format(path=str(path))})
    except Exception:
        return None
    raw = str(out.get("repr") if isinstance(out, dict) else out)
    return {"True": True, "False": False}.get(raw.strip())


def run_scene(task: dict[str, Any], run_dir: Path) -> Path:
    """The run's scene, named for what it is: ``walk_cycle-ai-take.casc``.

    Runs made before the files had names keep working: their ``scene.casc`` is found.
    """
    named = run_dir / f"{task['id']}-ai-take.casc"
    legacy = run_dir / "scene.casc"
    return legacy if legacy.exists() and not named.exists() else named


def new_run_dir(label: str) -> Path:
    """``runs/2026-12-02/walk_cycle-2337``: one folder per day, one per run inside it."""
    day = bench_home() / "runs" / time.strftime("%Y-%m-%d")
    base = f"{label}-{time.strftime('%H%M')}"
    path, n = day / base, 2
    while path.exists():
        path, n = day / f"{base}-{n}", n + 1
    return path


def run_agent(
    task: dict[str, Any],
    run_dir: Path,
    model: str | None = None,
    max_turns: int = 200,
) -> dict[str, Any]:
    """Copy the scene into ``run_dir`` and let a headless Claude animate it."""
    run_dir.mkdir(parents=True, exist_ok=True)
    scene = run_scene(task, run_dir)
    shutil.copy2(find_scene(task["scene"]), scene)
    if cascadeur_sees(scene) is False:
        raise RuntimeError(SANDBOX_HINT.format(path=scene))
    source = prepared(task).get("source")
    prompt = agent_prompt(task, scene, source)
    (run_dir / "prompt.md").write_text(prompt, encoding="utf-8")
    claude = shutil.which("claude")
    if not claude:
        raise RuntimeError("the claude CLI is not on PATH")
    cmd = [
        claude,
        "-p",
        prompt,
        "--output-format",
        "stream-json",
        "--verbose",
        "--mcp-config",
        str(mcp_config(run_dir)),
        "--strict-mcp-config",
        "--allowedTools",
        "mcp__cascadeur",
        "Read",
        # The user's own settings may allow more; the benchmark measures the MCP alone.
        "--disallowedTools",
        *SEALED_TOOLS,
        "--max-turns",
        str(max_turns),
    ]
    if model:
        cmd += ["--model", model]
    started = time.time()
    with (run_dir / "transcript.jsonl").open("w", encoding="utf-8") as out:
        proc = subprocess.run(cmd, stdout=out, stderr=subprocess.PIPE, text=True, check=False)
    meta = {
        "task": task["id"],
        "scene": str(scene),
        "model": model,
        "seconds": round(time.time() - started, 1),
        "exit_code": proc.returncode,
        "stderr_tail": proc.stderr[-2000:],
    }
    (run_dir / "run.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return meta


def transcript_stats(path: Path) -> dict[str, Any]:
    """What the agent did: tool calls by name, guides read, API lookups, errors, cost."""
    by_tool: dict[str, int] = {}
    guides: list[str] = []
    errors = 0
    final = None
    cost = None
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "result":
            final = event.get("result")
            cost = event.get("total_cost_usd")
        message = event.get("message") or {}
        for block in message.get("content") or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                name = block.get("name", "")
                if name.startswith("mcp__"):
                    name = name.split("__", 2)[-1]
                by_tool[name] = by_tool.get(name, 0) + 1
                if name == "cascadeur_guide":
                    guides.append((block.get("input") or {}).get("topic") or "index")
            elif block.get("type") == "tool_result" and block.get("is_error"):
                errors += 1
    return {
        "tool_calls": sum(by_tool.values()),
        "by_tool": dict(sorted(by_tool.items(), key=lambda kv: -kv[1])),
        "guides_read": guides,
        "api_lookups": by_tool.get("search_cascadeur_api", 0) + by_tool.get("get_cascadeur_api", 0),
        "tool_errors": errors,
        "finished": bool(final and "DONE" in final),
        "final_message": (final or "")[-1500:],
        "cost_usd": cost,
    }


# ----------------------------------------------------------------------------
# Score
# ----------------------------------------------------------------------------


def pops(tracks: dict[str, list[list[float]]], fps: float, jump_cm_s: float) -> list[dict]:
    """Frames where a point's speed changes by more than ``jump_cm_s`` in one frame."""
    out = []
    for name, track in tracks.items():
        v = [math.dist(a, b) * fps for a, b in zip(track, track[1:])]
        for i, (a, b) in enumerate(zip(v, v[1:])):
            if abs(b - a) > jump_cm_s:
                out.append({"point": name, "frame_index": i + 1, "speed_jump_cm_s": round(b - a)})
    return out


def loop_error_cm(tracks: dict[str, list[list[float]]], root: str | None) -> float:
    """How far the last pose is from the first, relative to the root (0 for a clean loop)."""
    if not tracks:
        return 0.0
    shift = [0.0, 0.0, 0.0]
    if root and root in tracks:
        shift = [b - a for a, b in zip(tracks[root][0], tracks[root][-1])]
    worst = 0.0
    for track in tracks.values():
        moved = [b - a - s for a, b, s in zip(track[0], track[-1], shift)]
        worst = max(worst, math.sqrt(sum(m * m for m in moved)))
    return round(worst, 2)


def side_by_side(
    ref_stills: list[Path],
    ai_stills: list[Path],
    out: Path,
    labels: list[str],
    cell_width: int = 300,
) -> Path:
    """Two rows: the tutorial on top, the AI below, matching moments in each column."""
    from PIL import Image, ImageDraw

    def cell(path: Path | None, h: int) -> Image.Image:
        if path is None or not Path(path).exists():
            return Image.new("RGB", (cell_width, h), (60, 20, 20))
        img = Image.open(path).convert("RGB")
        return img.resize((cell_width, max(1, int(cell_width * img.height / img.width))))

    cols = max(len(ref_stills), len(ai_stills))
    first = next((p for p in [*ref_stills, *ai_stills] if p and Path(p).exists()), None)
    if first is None:
        raise ValueError("no stills to compare")
    w0, h0 = Image.open(first).size
    h = int(cell_width * h0 / w0)
    gutter = 22
    sheet = Image.new("RGB", (cols * cell_width, 2 * (h + gutter)), (18, 18, 18))
    draw = ImageDraw.Draw(sheet)
    for row, (name, stills) in enumerate((("Tutorial", ref_stills), ("AI", ai_stills))):
        y = row * (h + gutter)
        for i in range(cols):
            img = cell(stills[i] if i < len(stills) else None, h)
            sheet.paste(img.crop((0, 0, cell_width, h)), (i * cell_width, y + gutter))
            label = f"{name}  {labels[i]}" if i < len(labels) else name
            draw.text((i * cell_width + 4, y + 4), label, fill=(235, 235, 235))
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    return out


def foot_slides(
    tracks: dict[str, list[list[float]]],
    frames: list[int],
    tolerance_cm: float,
    in_place: bool = False,
) -> tuple[dict[str, list[dict]], list[float]]:
    """Planted spans where a foot skates, read from the rig's own foot and toe points.

    ``in_place`` is a walk on the spot: the steady backward glide of the planted feet is
    taken out first, so only slipping against that glide counts. As in ``take_audit``, a
    foot counts only when its toe slips in the same frames (a heel lifting is not a skate).
    Returns the slides per foot and the glide removed, in cm per frame ``[x, z]``.
    """
    from poppet_mcp import digest as dg
    from poppet_mcp import pass_tools

    mains = [p for p in tracks if dg.is_main_point(p)]
    feet = [p for p in mains if "foot" in p.lower()]
    toes = [p for p in mains if any(w in p.lower() for w in ("toe", "ball"))]
    belt = dg.estimate_belt(tracks, feet + toes) if in_place else [0.0, 0.0]
    # On a belt a foot that slips at up to 60% of the belt's speed still counts as planted,
    # so an uneven glide is caught as a slide instead of being read as a foot in the air.
    still_cm = max(1.0, dg.BELT_SLIP_SHARE * math.hypot(*belt))

    def slides(name: str) -> list[dict]:
        track = dict(zip(frames, dg.remove_belt(tracks[name], belt)))
        return pass_tools.planted_slides(track, 3.0, still_cm, tolerance_cm)

    out = {}
    for foot in feet:
        found = slides(foot)
        toe = next((t for t in toes if t.lower()[-2:] == foot.lower()[-2:]), None)
        if found and toe:
            toe_spans = [s["span"] for s in slides(toe)]
            found = [
                s
                for s in found
                if any(a <= s["span"][1] and s["span"][0] <= b for a, b in toe_spans)
            ]
        if found:
            out[foot] = found
    return out, [round(v, 2) for v in belt]


def matching_frames(fractions: list[float], frames: list[int]) -> list[int]:
    a, b = frames
    return [round(a + f * (b - a)) for f in fractions]


def score(task: dict[str, Any], run_dir: Path) -> dict[str, Any]:
    """Hard checks, the reference match and the side-by-side sheet for one run."""
    from poppet_mcp import digest as dg
    from poppet_mcp import pass_ledger, pass_tools
    from poppet_mcp import pipeline_tools as pt
    from poppet_mcp import server as srv

    os.environ.setdefault("POPPET_LEDGER", str(run_dir / "pass-ledger.json"))
    os.environ.setdefault("POPPET_AUTOSAVE", "0")
    checks_cfg = {
        "planted_slide_cm": 1.0,
        "pop_speed_jump_cm_s": 400.0,
        "fps": 30.0,
        **task["checks"],
    }
    a, b = task["frames"]
    scene = run_scene(task, run_dir)
    if not scene.exists() or cascadeur_sees(scene) is False:
        why = (
            f"no {scene.name} in the run folder" if not scene.exists() else "Cascadeur can't see it"
        )
        return _unscored(task, run_dir, f"Not scored: {why}. {SANDBOX_HINT.format(path=scene)}")
    try:
        srv.load_scene(str(scene))
    except Exception as exc:
        return _unscored(task, run_dir, f"Not scored: the scene didn't load ({exc}).")
    pt.use_scene(srv.get_scene_info().get("scene_name") or scene.name)
    fps = float(checks_cfg["fps"])

    audit = pass_tools.take_audit(
        a, b, weapon_joint=None, slide_tolerance_cm=checks_cfg["planted_slide_cm"]
    )
    status = pass_ledger.status(pt.scene_key())
    in_place = bool(checks_cfg.get("in_place"))
    take = dg.digest_take(
        a, b, fps=fps, out_dir=str(run_dir / "digest"), in_place=True if in_place else None
    )
    take_full = json.loads(Path(take["digest_json"]).read_text(encoding="utf-8"))
    points, _contacts, _com, root = dg._default_points()
    tracks = pt._sample(points[: dg.MAX_POINTS], a, b, 1)
    popped = pops(tracks, fps, float(checks_cfg["pop_speed_jump_cm_s"]))
    # The audit reads joints by their Unreal names; the rig's own points are read here too,
    # so a rig that names them differently is still checked.
    slides, belt = foot_slides(
        tracks, list(range(a, b + 1)), float(checks_cfg["planted_slide_cm"]), in_place
    )
    lowest = min(
        (p[1] for name, t in tracks.items() if dg.is_main_point(name) for p in t), default=0
    )
    audit_slides = [] if in_place else audit.get("foot_slides")

    hard = {
        "no_floor_penetration": not audit.get("floor") and lowest >= -1.0,
        "no_sliding_feet": not audit_slides and not slides,
        "no_held_step_jumps": not audit.get("held_jumps"),
        "no_pops": not popped,
        "full_physics_pass": "physics" not in status.get("missing", {}),
    }
    if "loop_tolerance_cm" in checks_cfg:
        loop = loop_error_cm(tracks, root)
        hard["loop_closes"] = loop <= float(checks_cfg["loop_tolerance_cm"])
    result: dict[str, Any] = {
        "task": task["id"],
        "hard_checks": hard,
        "hard_passed": all(hard.values()),
        "audit_problems": audit.get("problems", [])[:20],
        "foot_slides": slides,
        "lowest_point_cm": round(lowest, 2),
        "pops": popped[:20],
        "take_chart": take["chart"],
    }
    if in_place:
        result["in_place_glide_cm_per_frame"] = belt
    refs = prepared(task)
    human = refs.get("result")
    if human:
        ref = json.loads(Path(human["digest_json"]).read_text(encoding="utf-8"))
        match = dg.compare(ref, take_full, cyclic=is_loop(task))
        result["reference_match"] = match
        fractions = [s["t"] / ref["duration_s"] if ref["duration_s"] else 0 for s in ref["stills"]]
        fractions = [min(1.0, max(0.0, f)) for f in fractions]
        # For a loop, pair each tutorial still with the AI frame at the same point of the loop.
        shift = match.get("phase_shift_frac") or 0.0
        want = matching_frames([(f + shift) % 1.0 if shift else f for f in fractions], [a, b])
        render_dir = run_dir / "render"
        step = max(1, (b - a) // 48)
        pt.render_frames(
            a,
            b,
            str(render_dir),
            frame_step=step,
            camera_preset=task["camera"],
            encode_mp4=True,
            fps=int(fps),
        )
        rendered = sorted(render_dir.glob("[0-9][0-9][0-9][0-9].png"))
        by_frame = {int(p.stem): p for p in rendered}
        ai = [by_frame[min(by_frame, key=lambda f: abs(f - w))] if by_frame else None for w in want]
        ref_stills = [Path(st["path"]) for st in ref["stills"]]
        labels = [f"{f:.0%}" for f in fractions]
        result["side_by_side"] = str(
            side_by_side(ref_stills, ai, run_dir / "side_by_side.png", labels)
        )
    else:
        result["reference_match"] = None
        result["note"] = "No prepared tutorial result: run `cascadeur-bench prepare` first."
    transcript = run_dir / "transcript.jsonl"
    if transcript.exists():
        result["agent"] = transcript_stats(transcript)
    (run_dir / "scores.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    (run_dir / "report.md").write_text(report_md(task, result), encoding="utf-8")
    return result


def _unscored(task: dict[str, Any], run_dir: Path, verdict: str) -> dict[str, Any]:
    """A run that can't be scored still gets scores.json and report.md, saying why."""
    result: dict[str, Any] = {
        "task": task["id"],
        "verdict": verdict,
        "hard_checks": {},
        "hard_passed": False,
        "reference_match": None,
        "take_chart": "",
    }
    transcript = run_dir / "transcript.jsonl"
    if transcript.exists():
        result["agent"] = transcript_stats(transcript)
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "scores.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    (run_dir / "report.md").write_text(report_md(task, result), encoding="utf-8")
    return result


def report_md(task: dict[str, Any], r: dict[str, Any]) -> str:
    tick = {True: "pass", False: "FAIL", None: "n/a"}
    lines = [
        f"# {task['title']}",
        "",
        f"Tutorial: {task['tutorial']}",
        "",
        *([f"**{r['verdict']}**", ""] if r.get("verdict") else []),
        "## Hard checks",
        "",
        *[f"- {k.replace('_', ' ')}: {tick[v]}" for k, v in r["hard_checks"].items()],
        "",
        "## Against the tutorial's result",
        "",
    ]
    match = r.get("reference_match")
    if match:
        lines += [f"- {k.replace('_', ' ')}: {tick[v]}" for k, v in match["checks"].items()]
        for key in (
            "duration_ratio",
            "motion_curve_correlation",
            "support_agreement",
            "key_pose_max_offset_frames",
            "com_range_ratio",
            "phase_shift_frac",
        ):
            if key in match:
                lines.append(f"- {key.replace('_', ' ')} = {match[key]}")
    else:
        lines.append("- not scored (no prepared reference)")
    if r.get("side_by_side"):
        lines += ["", f"Side by side: {r['side_by_side']}"]
    if r.get("take_chart"):
        lines += ["", "## The take", "", "```", r["take_chart"], "```"]
    agent = r.get("agent")
    if agent:
        lines += [
            "",
            "## What the agent did",
            "",
            f"- {agent['tool_calls']} tool calls, {agent['tool_errors']} errors, "
            f"{agent['api_lookups']} API lookups, finished: {agent['finished']}",
            f"- guides read: {', '.join(agent['guides_read']) or 'none'}",
            f"- top tools: {', '.join(f'{k} {v}' for k, v in list(agent['by_tool'].items())[:8])}",
        ]
        if agent.get("cost_usd") is not None:
            lines.append(f"- cost: ${agent['cost_usd']:.2f}")
    return "\n".join(lines) + "\n"


# ----------------------------------------------------------------------------
# Judge: a vision pass over the side-by-side sheet
# ----------------------------------------------------------------------------


def judge_prompt(task: dict[str, Any], sheet: Path) -> str:
    return "\n".join(
        [
            RUBRIC.read_text(encoding="utf-8"),
            "",
            f"Task: {task['title']}. Brief: {task['brief'].strip()}",
            f"Read the image {sheet}. The top row is the tutorial (made by hand by a "
            "professional animator), the bottom row the AI, at matching moments.",
            "Answer with only the JSON object described above.",
        ]
    )


def parse_judge(text: str) -> dict[str, Any]:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("the judge did not return JSON")
    data = json.loads(m.group(0))
    lines = data.get("scores", {})
    worse = [k for k, v in lines.items() if v.get("tutorial", 0) - v.get("ai", 0) > 1]
    data["lines_more_than_1_below_tutorial"] = worse
    data["judge_passed"] = bool(lines) and not worse
    return data


def judge(task: dict[str, Any], run_dir: Path, model: str | None = None) -> dict[str, Any]:
    sheet = run_dir / "side_by_side.png"
    if not sheet.exists():
        raise FileNotFoundError(f"{sheet} not found: run score first")
    claude = shutil.which("claude")
    if not claude:
        raise RuntimeError("the claude CLI is not on PATH")
    cmd = [claude, "-p", judge_prompt(task, sheet), "--allowedTools", "Read"]
    if model:
        cmd += ["--model", model]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
    data = parse_judge(proc.stdout)
    (run_dir / "judge.json").write_text(json.dumps(data, indent=1), encoding="utf-8")
    return data
