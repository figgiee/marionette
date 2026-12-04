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
CAMERAS = {
    "side_left",
    "side_right",
    "three_quarter",
    "three_quarter_right",
    "three_quarter_right_high",
    "front",
    "back",
    "game_topdown",
}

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
    env = os.environ.get("MARIONETTE_BENCH_DIR")
    if env:
        return Path(env)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "marionette" / "bench"


def find_scene(spec: str) -> Path:
    """The task's scene: an absolute path, or a path inside the Cascadeur install."""
    path = Path(spec)
    if path.is_absolute():
        return path
    from marionette_mcp.knowledge import find_install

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


def is_walk(task: dict[str, Any]) -> bool:
    """A loop whose size is a stride and a hip bob: a walk on the spot, or a task that
    carries the tutorial's own gait numbers. A weight shift loops too and is not one."""
    return is_loop(task) and bool(
        (task.get("checks") or {}).get("in_place") or (task.get("reference") or {}).get("gait")
    )


def one_loop_s(task: dict[str, Any]) -> float:
    """How long one pass of the tutorial's loop plays.

    ``reference.loop_s`` when the task carries the period measured in the tutorial's video
    (a screen recording need not play in real time). Otherwise the task's frames at its
    frame rate: the last frame of a loop repeats the first, so 0-32 plays 32 frames.
    """
    measured = (task.get("reference") or {}).get("loop_s")
    if measured:
        return float(measured)
    a, b = task["frames"]
    fps = float(task.get("checks", {}).get("fps", 30.0))
    return (b - a) / fps


def prepare(task: dict[str, Any], frames: int = 24) -> dict[str, Any]:
    """Download the tutorial, then cut the tutorial's source and result clips and digest each.

    The video downloads as soon as the task has its URL, so someone can watch it to fill
    in the ranges. For a task whose result ``loops``, a result range longer than one pass
    is cut down to one pass from its start; the comparison lines the phase up later.
    """
    from marionette_mcp import digest as dg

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
            full_end = end
            if kind == "result" and is_loop(task) and end - start > 1.5 * one_loop_s(task):
                end = start + one_loop_s(task)
            path = cut_clip(video, start, end, refs_dir(task) / f"{kind}.mp4")
        else:
            continue
        # Full-size stills: the judge reads them cropped to the figure.
        d = dg.digest_video(
            str(path), frames=frames, out_dir=str(refs_dir(task) / kind), still_width=1280
        )
        out[kind] = {"clip": str(path), "digest_json": d["digest_json"], "sheet": d["sheet"]}
        if rng and not isinstance(rng, str):
            out[kind]["cut_s"] = [round(start, 3), round(end, 3)]
            loop = end - start
            if kind == "result" and is_loop(task) and full_end - end >= loop:
                # The yardstick for this task: the tutorial's next pass against its first.
                # A take cannot be asked to match the tutorial closer than the tutorial
                # matches itself, and a wrong loop length shows here as a phase that is
                # not near 0 (live: a 49-frame cut of a 32-frame walk gave 0.30).
                again = cut_clip(video, end, end + loop, refs_dir(task) / "result_next_pass.mp4")
                d2 = dg.digest_video(
                    str(again), frames=frames, out_dir=str(refs_dir(task) / "result_next_pass")
                )
                own = dg.compare(
                    json.loads(Path(d["digest_json"]).read_text(encoding="utf-8")),
                    json.loads(Path(d2["digest_json"]).read_text(encoding="utf-8")),
                    cyclic=True,
                )
                out[kind]["tutorial_against_itself"] = own
                phase = own.get("phase_shift_frac") or 0.0
                if min(phase, 1.0 - phase) > 0.1:
                    out[kind]["warning"] = (
                        f"The tutorial's next pass lines up {phase:.2f} of a loop away from "
                        f"its first: {loop:.3f} s is probably not one loop of this tutorial. "
                        "Check the task's frames, or set reference.loop_s."
                    )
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
                "args": ["-c", "from marionette_mcp.server import main; main()"],
                "env": {
                    "MARIONETTE_AUTOSAVE_DIR": str(run_dir / "autosave"),
                    "MARIONETTE_LEDGER": str(run_dir / "pass-ledger.json"),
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
    "%LOCALAPPDATA%, so the file exists only in that shell's view. Set MARIONETTE_BENCH_DIR to "
    "a folder both can see (for example under %TEMP%) and run prepare again."
)


def cascadeur_sees(path: Path) -> bool | None:
    """Whether Cascadeur's own process can see ``path`` (None when it can't be asked)."""
    from marionette_mcp import server as srv

    try:
        out = srv._connection().request("exec_csc", {"code": _EXISTS_CODE.format(path=str(path))})
    except Exception:
        return None
    raw = str(out.get("repr") if isinstance(out, dict) else out)
    return {"True": True, "False": False}.get(raw.strip())


def run_scene(task: dict[str, Any], run_dir: Path) -> Path:
    """The run's scene, named for the run: ``walk_cycle-0452-ai-take.casc``.

    Every run used to be ``walk_cycle-ai-take.casc``, and two of them open at once sent
    tools to the wrong tab (live: "matched 2 open scenes" in a sealed run). A folder that
    already holds a take keeps it: an older run's ``walk_cycle-ai-take.casc``, a copied
    run's file under its first name, or a ``scene.casc`` from before files had names.
    """
    named = run_dir / f"{run_dir.name}-ai-take.casc"
    if named.exists():
        return named
    older = sorted(run_dir.glob("*-ai-take.casc")) if run_dir.is_dir() else []
    if len(older) == 1:
        return older[0]
    by_task = run_dir / f"{task['id']}-ai-take.casc"
    if by_task.exists():
        return by_task
    legacy = run_dir / "scene.casc"
    return legacy if legacy.exists() else named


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
    files_read: list[str] = []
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
                if name == "Read":
                    files_read.append(str((block.get("input") or {}).get("file_path") or ""))
            elif block.get("type") == "tool_result" and block.get("is_error"):
                errors += 1
    return {
        "tool_calls": sum(by_tool.values()),
        "by_tool": dict(sorted(by_tool.items(), key=lambda kv: -kv[1])),
        "guides_read": guides,
        # Read is allowed so the agent can look at its renders. Anything read that is not
        # a picture is knowledge from outside the server (live: a Cascadeur primer in the
        # user's own skills folder, read in every run).
        "other_files_read": sorted(
            {f for f in files_read if f and not f.lower().endswith((".png", ".jpg", ".jpeg"))}
        ),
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
    ai_labels: list[str] | None = None,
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
    rows = (("Tutorial", ref_stills, labels), ("AI", ai_stills, ai_labels or labels))
    for row, (name, stills, row_labels) in enumerate(rows):
        y = row * (h + gutter)
        for i in range(cols):
            img = cell(stills[i] if i < len(stills) else None, h)
            sheet.paste(img.crop((0, 0, cell_width, h)), (i * cell_width, y + gutter))
            label = f"{name}  {row_labels[i]}" if i < len(row_labels) else name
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
    taken out first, so only slipping against that glide counts, and a foot is planted
    while it is low and not swinging forward (a foot held still on a moving belt slides).
    As in ``take_audit``, a foot counts only when its toe slips in the same frames (a heel
    lifting is not a skate).

    In place, a rig that carries its heels (``foot_Self0Point``) is read where the foot
    touches the floor, exactly as the digest reads it: at each heel and each ball while it
    is within ``FLAT_TOL_CM`` of the floor under it, against the floor speed measured while
    a foot is flat. The ankle rides over the heel and ahead of the ball, so it strays from
    the glide by centimetres on a walk whose feet never slip.
    Returns the slides per point and the glide removed, in cm per frame ``[x, z]``.
    """
    from marionette_mcp import digest as dg
    from marionette_mcp import pass_tools

    mains = [p for p in tracks if dg.is_main_point(p)]
    feet = [p for p in mains if "foot" in p.lower()]
    toes = [p for p in mains if any(w in p.lower() for w in ("toe", "ball"))]
    heels = [p for p in tracks if dg.is_heel_point(p)]
    belt = dg.estimate_belt(tracks, feet + heels + toes) if in_place else [0.0, 0.0]
    on_belt = math.hypot(*belt) > 1e-6
    if on_belt and heels and toes:
        found = {
            p: dg.belt_slides(
                tracks[p], belt, frames, tolerance_cm, dg.FLAT_TOL_CM, dg.sole_floor(tracks[p]), 1
            )
            for p in heels + toes
        }
        return {p: s for p, s in found.items() if s}, [round(v, 2) for v in belt]

    def slides(name: str) -> list[dict]:
        if on_belt:
            # On a belt a foot is planted while it is low and not swinging forward, however
            # unevenly it glides: a foot that is held and then snapped back is a slide,
            # not a foot in the air.
            return dg.belt_slides(tracks[name], belt, frames, tolerance_cm)
        return pass_tools.planted_slides(dict(zip(frames, tracks[name])), 3.0, 1.0, tolerance_cm)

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


GAIT_MEASURES = ("stride_cm", "hip_bob_cm", "swing_lift_cm", "step_mismatch_cm")


def gait_measures(tracks: dict[str, list[list[float]]], root: str | None) -> dict[str, float]:
    """The size of a walk in three numbers a still can't show a vision model.

    ``stride_cm`` is the widest the two ankles get apart along the floor, ``hip_bob_cm`` how
    far the pelvis rises and falls, ``swing_lift_cm`` how far the weaker foot's ankle lifts
    off its lowest height. At 400 px a figure's 8 cm bob is under 20 px. ``step_mismatch_cm``
    is the most one foot's path differs from the other's half a cycle later, mirrored: in a
    three-quarter view the near and far step look different even when it is 0.
    """
    ankles = sorted(n for n in tracks if "foot" in n.lower())
    out: dict[str, float] = {}
    if len(ankles) >= 2:
        left, right = tracks[ankles[0]], tracks[ankles[1]]
        out["stride_cm"] = round(
            max(((a[0] - b[0]) ** 2 + (a[2] - b[2]) ** 2) ** 0.5 for a, b in zip(left, right)), 1
        )
        lifts = [max(p[1] for p in t) - min(p[1] for p in t) for t in (left, right)]
        out["swing_lift_cm"] = round(min(lifts), 1)
        n = len(left) - 1  # the last frame of a loop repeats the first
        if n >= 2 and n % 2 == 0:
            # One step against the other, half a cycle on and mirrored across the midline.
            mid = sum(p[0] for t in (left, right) for p in t[:n]) / (2 * n)
            out["step_mismatch_cm"] = round(
                max(
                    ((a[0] + b[0] - 2 * mid) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2) ** 0.5
                    for a, b in ((left[f], right[(f + n // 2) % n]) for f in range(n))
                ),
                1,
            )
    if root and tracks.get(root):
        heights = [p[1] for p in tracks[root]]
        out["hip_bob_cm"] = round(max(heights) - min(heights), 1)
    return out


def gait_against_tutorial(task: dict[str, Any], measured: dict[str, float]) -> dict[str, Any]:
    """Each gait number next to the tutorial's, where the task has one.

    The tutorial's numbers are read off its stills and so are rough; ``share`` is the take's
    number as a share of the tutorial's.
    """
    wanted = task.get("reference", {}).get("gait", {})
    out: dict[str, Any] = {}
    for key in GAIT_MEASURES:
        if key not in measured:
            continue
        row: dict[str, Any] = {"ai": measured[key]}
        if wanted.get(key):
            row["tutorial"] = float(wanted[key])
            row["share"] = round(measured[key] / float(wanted[key]), 2)
        out[key] = row
    return out


def left_heel_strike(supports: list[str]) -> int | None:
    """The sample where the left foot comes down, read from per-frame supports of a loop."""

    def left_down(label: str) -> bool:
        return "L foot" in label or label == "both feet"

    n = len(supports)
    for i in range(n):
        if left_down(supports[i]) and not left_down(supports[i - 1]):
            return i
    return None


def loop_pairing(
    task: dict[str, Any], take: dict[str, Any], motion_shift: float | None
) -> dict[str, Any]:
    """How a looping take is lined up with the tutorial's loop: ``shift`` and how it was found.

    A tutorial still at fraction ``f`` of its loop is paired with the take at ``f + shift``.
    When the task says where in the tutorial's loop the left heel strikes
    (``reference.left_heel_strike_frac``), the take's own left heel strike is put on it, so
    a column shows the same point of the stride in both rows. Without that mark the shift
    comes from lining up the two motion curves, which for a walk in place is a guess (five
    takes of one walk gave shifts from 0.09 to 0.99), and the pairing says so.
    """
    mark = (task.get("reference") or {}).get("left_heel_strike_frac")
    supports = take.get("per_frame_support") or []
    strike = left_heel_strike(supports) if supports else None
    if isinstance(mark, (int, float)) and strike is not None and len(supports) > 1:
        shift = (strike / (len(supports) - 1) - float(mark)) % 1.0
        return {
            "shift": round(shift, 3),
            "aligned": True,
            "how": "left heel strike on left heel strike",
        }
    return {
        "shift": float(motion_shift or 0.0),
        "aligned": False,
        "how": "motion curves lined up; rough for a cycle in place",
    }


def yardstick(task: dict[str, Any], human: dict[str, Any]) -> dict[str, Any] | None:
    """The tutorial against its own next pass, measured as a take is measured now.

    The next pass is cut exactly one loop after the first, so the two are lined up with no
    shift rather than by searching for one; key poses are counted once per pose. Read from
    the digests ``prepare`` saved; ``prepared.json``'s stored numbers are the fallback.
    """
    from marionette_mcp import digest as dg

    first = Path(human.get("digest_json") or "")
    again = refs_dir(task) / "result_next_pass" / "digest.json"
    if first.is_file() and again.is_file():
        return dg.compare(
            json.loads(first.read_text(encoding="utf-8")),
            json.loads(again.read_text(encoding="utf-8")),
            cyclic=True,
            shift_frac=0.0,
        )
    return human.get("tutorial_against_itself")


KEY_POSE_SLACK_FRAMES = 1.0  # my estimate: how much further off than the tutorial's own pass


def against_the_yardstick(match: dict[str, Any], itself: dict[str, Any] | None) -> dict[str, Any]:
    """Set the bars of a loop's match by how well the tutorial matches its own next pass.

    The fixed bars (curve correlation 0.7, key poses within 2 frames) were guesses: live,
    the walk tutorial's next pass landed 2.4 to 3.0 frames from its first and failed its
    own key check. With the yardstick from ``prepare``, key poses may be as far off as the
    tutorial's own pass plus ``KEY_POSE_SLACK_FRAMES``, and the correlation bar drops to
    0.1 under the tutorial's own when that is lower than 0.7. Offsets are in the take's
    frames, the yardstick's in the reference's; both loops are the same length when the
    duration check passes.
    """
    if not itself:
        return match
    match = dict(match, checks=dict(match["checks"]))
    yard = {
        k: itself[k]
        for k in ("motion_curve_correlation", "key_pose_max_offset_frames", "phase_shift_frac")
        if itself.get(k) is not None
    }
    match["tutorial_against_itself"] = yard
    own_corr = yard.get("motion_curve_correlation")
    corr = match.get("motion_curve_correlation")
    if own_corr is not None and corr is not None:
        bar = round(min(0.7, own_corr - 0.1), 3)
        match["checks"].pop("motion_curve_corr_0.7", None)
        match["checks"][f"motion_curve_corr_{bar:g}"] = corr >= bar
    own_keys = yard.get("key_pose_max_offset_frames")
    keys = match.get("key_pose_max_offset_frames")
    if own_keys is not None and keys is not None:
        bar = round(max(2.0, own_keys + KEY_POSE_SLACK_FRAMES), 1)
        match["checks"].pop("key_poses_within_2_frames", None)
        match["checks"][f"key_poses_within_{bar:g}_frames"] = keys <= bar
    return match


def matching_frames(fractions: list[float], frames: list[int]) -> list[int]:
    a, b = frames
    return [round(a + f * (b - a)) for f in fractions]


def score(task: dict[str, Any], run_dir: Path) -> dict[str, Any]:
    """Hard checks, the reference match and the side-by-side sheet for one run."""
    from marionette_mcp import digest as dg
    from marionette_mcp import pass_ledger, pass_tools
    from marionette_mcp import pipeline_tools as pt
    from marionette_mcp import server as srv

    os.environ.setdefault("MARIONETTE_LEDGER", str(run_dir / "pass-ledger.json"))
    os.environ.setdefault("MARIONETTE_AUTOSAVE", "0")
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
    try:
        # By file path: a tab of the same name from another run can't be scored instead.
        pt.use_scene(str(scene))
    except Exception:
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
        "audit_problems": audit.model_dump()["problems"][:20],
        "foot_slides": slides,
        "lowest_point_cm": round(lowest, 2),
        "pops": popped[:20],
        "take_chart": take["chart"],
    }
    if in_place:
        result["in_place_glide_cm_per_frame"] = belt
        # Every slip, also one under the bar: ``foot_slides`` lists only the failures.
        worst = ((take_full.get("in_place") or {}).get("worst_slip") or {}).get("cm")
        if worst is not None:
            result["worst_slip_cm"] = worst
    if is_walk(task):
        result["gait"] = gait_against_tutorial(task, gait_measures(tracks, root))
    refs = prepared(task)
    human = refs.get("result")
    if human:
        ref = json.loads(Path(human["digest_json"]).read_text(encoding="utf-8"))
        searched = dg.compare(ref, take_full, cyclic=is_loop(task))
        match = searched
        # For a loop, pair each tutorial still with the AI frame at the same point of the loop.
        shift = 0.0
        if is_loop(task):
            result["pairing"] = loop_pairing(task, take_full, searched.get("phase_shift_frac"))
            shift = result["pairing"]["shift"]
            if result["pairing"]["aligned"]:
                # Timing is judged against the stride: the take's left heel strike on the
                # tutorial's. A walk's two steps are mirror images, so the motion curves
                # alone fit about as well at two shifts; the search picked whichever hid
                # a take whose slow moments came at another point of the stride.
                match = dg.compare(ref, take_full, cyclic=True, shift_frac=shift)
                match["curve_search"] = {
                    k: searched.get(k) for k in ("phase_shift_frac", "motion_curve_correlation")
                }
        match = against_the_yardstick(match, yardstick(task, human))
        result["reference_match"] = match
        fractions = [s["t"] / ref["duration_s"] if ref["duration_s"] else 0 for s in ref["stills"]]
        fractions = [min(1.0, max(0.0, f)) for f in fractions]
        want = matching_frames([(f + shift) % 1.0 if shift else f for f in fractions], [a, b])
        render_dir = run_dir / "render"
        step = max(1, (b - a) // 48)
        render_whole(
            lambda: pt.render_frames(
                a,
                b,
                str(render_dir),
                frame_step=step,
                camera_preset=task["camera"],
                encode_mp4=True,
                fps=int(fps),
            ),
            render_dir,
        )
        video = render_dir / "take.mp4"
        if video.is_file() and step == 1:
            # Like for like: the tutorial is a video, so its curve is motion in the picture,
            # while the match above reads the take's body speed. A walk's swinging foot is
            # fastest mid-swing in 3D but need not change the picture most there. Kept beside
            # the match until live takes show which of the two follows the tutorial.
            try:
                seen = dg.digest_video(
                    str(video),
                    start_s=0.0,
                    end_s=(b - a) / fps,
                    out_dir=str(run_dir / "render_digest"),
                )
                as_seen = json.loads(Path(seen["digest_json"]).read_text(encoding="utf-8"))
                pairing = result.get("pairing") or {}
                result["reference_match_video"] = against_the_yardstick(
                    dg.compare(
                        ref,
                        as_seen,
                        cyclic=is_loop(task),
                        shift_frac=pairing.get("shift") if pairing.get("aligned") else None,
                    ),
                    yardstick(task, human),
                )
            except Exception as exc:  # the score stands without it
                result["reference_match_video"] = {"error": str(exc)}
        rendered = sorted(render_dir.glob("[0-9][0-9][0-9][0-9].png"))
        by_frame = {int(p.stem): p for p in rendered}
        ai = [by_frame[min(by_frame, key=lambda f: abs(f - w))] if by_frame else None for w in want]
        ref_stills = [Path(st["path"]) for st in ref["stills"]]
        labels = [f"{f:.0%}" for f in fractions]
        # The AI row carries its own frame numbers: what the judge says about a column can
        # then be checked against the take.
        ai_labels = [f"frame {int(p.stem)}" if p else "missing" for p in ai]
        result["side_by_side"] = str(
            side_by_side(ref_stills, ai, run_dir / "side_by_side.png", labels, ai_labels=ai_labels)
        )
        pages = judge_pages(ref_stills, ai, run_dir, labels, ai_labels=ai_labels)
        result["judge_pages"] = [str(p) for p in pages]
        # Kept so the blind judge can lay the same stills out without their names.
        result["judge_inputs"] = {
            "ref_stills": [str(p) for p in ref_stills],
            "ai_stills": [str(p) if p else None for p in ai],
        }
    else:
        result["reference_match"] = None
        result["note"] = "No prepared tutorial result: run `marionette-bench prepare` first."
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
        own = match.get("tutorial_against_itself")
        if own:
            lines.append(
                "- the yardstick, the tutorial's next pass against its first: "
                + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in own.items())
            )
    else:
        lines.append("- not scored (no prepared reference)")
    if r.get("gait"):
        lines += ["", "## Size of the walk", ""]
        for key, row in r["gait"].items():
            against = (
                f" (tutorial about {row['tutorial']:g}, so {row['share']:.0%} of it)"
                if "tutorial" in row
                else ""
            )
            lines.append(f"- {key[:-3].replace('_', ' ')}: {row['ai']:g} cm{against}")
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
        if agent.get("other_files_read"):
            lines.append(
                "- files read from outside the server (knowledge the tools did not give): "
                + ", ".join(agent["other_files_read"])
            )
        if agent.get("cost_usd") is not None:
            lines.append(f"- cost: ${agent['cost_usd']:.2f}")
    return "\n".join(lines) + "\n"


# Judge pages: the same comparison, at a size a vision model can read
# ----------------------------------------------------------------------------

# A vision model scales an image down to about 1568 px on its long side before it looks.
# The one-strip sheet is 300 px per still, 7200 px wide for a walk: after that scaling a
# figure is about 30 px tall, and the judge called a 13.5 degree lean "bolt upright".
JUDGE_PAGE_PX = 1560
JUDGE_PER_PAGE = 6


def motion_box(
    stills: list[Path | None], pad: float = 0.15, threshold: int = 28
) -> list[float] | None:
    """Where the figure is across the stills: ``[x0, y0, x1, y1]`` as fractions of the frame.

    It is the box around every pixel that changes from still to still (the moving
    figure; a static floor and background drop out), with ``pad`` of its size added on
    each side. ``None`` when there is nothing to gain: fewer than two stills, nothing
    moves, or the motion already fills most of the frame.
    """
    from PIL import Image, ImageChops

    lo = hi = None
    for path in stills:
        if path is None or not Path(path).exists():
            continue
        img = Image.open(path).convert("L")
        img = img.resize((320, max(1, round(320 * img.height / img.width))))
        if lo is None:
            lo = hi = img
        elif img.size == lo.size:
            lo, hi = ImageChops.darker(lo, img), ImageChops.lighter(hi, img)
    if lo is None or lo is hi:
        return None
    moved = ImageChops.difference(hi, lo).point(lambda v: 255 if v >= threshold else 0)
    box = moved.getbbox()
    if box is None:
        return None
    w, h = lo.size
    x0, y0, x1, y1 = box[0] / w, box[1] / h, box[2] / w, box[3] / h
    px, py = pad * (x1 - x0), pad * (y1 - y0)
    x0, y0, x1, y1 = max(0.0, x0 - px), max(0.0, y0 - py), min(1.0, x1 + px), min(1.0, y1 + py)
    area = (x1 - x0) * (y1 - y0)
    if area > 0.85 or area < 0.002:
        return None
    return [round(v, 4) for v in (x0, y0, x1, y1)]


def odd_sized_frames(render_dir: Path) -> list[int]:
    """Rendered frames whose picture size differs from most of the others."""
    from PIL import Image

    sizes = {}
    for path in sorted(render_dir.glob("[0-9][0-9][0-9][0-9].png")):
        with Image.open(path) as im:
            sizes[int(path.stem)] = im.size
    if not sizes:
        return []
    usual = max(set(sizes.values()), key=list(sizes.values()).count)
    return [f for f, size in sizes.items() if size != usual]


def render_whole(render, render_dir: Path, tries: int = 2) -> None:
    """Render, and render again when some frames came out at another size.

    Live (E21, 2026-12-02) frames 0-6 of a render came out as a 640x480 viewport inside a
    1280x720 frame: the judge page then showed the take as a speck and no video was
    written. A render that is still uneven after ``tries`` stops the score.
    """
    for _ in range(max(1, tries)):
        render()
        odd = odd_sized_frames(render_dir)
        if not odd:
            return
    raise RuntimeError(
        f"frames {odd} of the render in {render_dir} kept coming out at another size "
        "than the rest; the judge pages would not be fair. Check Cascadeur's viewport."
    )


def judge_pages(
    ref_stills: list[Path],
    ai_stills: list[Path | None],
    out_dir: Path,
    labels: list[str],
    per_page: int = JUDGE_PER_PAGE,
    page_width: int = JUDGE_PAGE_PX,
    ai_labels: list[str] | None = None,
    names: tuple[str, str] = ("Tutorial", "AI"),
    prefix: str = "judge_page",
    ai_on_top: bool = False,
) -> list[Path]:
    """The side-by-side comparison as pages a vision model can read at full size.

    ``names`` label the top and the bottom row; ``ai_on_top`` puts the AI's stills in the
    top row (the blind judge reads both orders under the names A and B).

    Each page holds ``per_page`` matching moments, tutorial on top and AI below, and is at
    most ``page_width`` px wide. Each row is cropped to where its figure moves
    (``motion_box``), with one crop for the whole row so the figure keeps its place from
    still to still, and the figure fills the cell.
    """
    from PIL import Image, ImageDraw

    cell_w = max(40, page_width // per_page)
    max_h = int(cell_w * 2.4)
    gutter = 22
    rows = []
    order = [(list(ref_stills), labels), (list(ai_stills), ai_labels or labels)]
    if ai_on_top:
        order.reverse()
    for name, (stills, row_labels) in zip(names, order):
        first = next((p for p in stills if p and Path(p).exists()), None)
        if first is None:
            rows.append((name, stills, None, cell_w * 9 // 16, row_labels))
            continue
        w0, h0 = Image.open(first).size
        box = motion_box(stills) or [0.0, 0.0, 1.0, 1.0]
        crop = (
            int(box[0] * w0),
            int(box[1] * h0),
            max(int(box[0] * w0) + 1, int(box[2] * w0)),
            max(int(box[1] * h0) + 1, int(box[3] * h0)),
        )
        aspect = (crop[3] - crop[1]) / (crop[2] - crop[0])
        rows.append((name, stills, crop, min(max_h, max(1, int(cell_w * aspect))), row_labels))

    def cell(path: Path | None, crop, h: int) -> Image.Image:
        tile = Image.new("RGB", (cell_w, h), (18, 18, 18))
        if path is None or crop is None or not Path(path).exists():
            return Image.new("RGB", (cell_w, h), (60, 20, 20))
        img = Image.open(path).convert("RGB").crop(crop)
        scale = min(cell_w / img.width, h / img.height)
        img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))))
        tile.paste(img, ((cell_w - img.width) // 2, (h - img.height) // 2))
        return tile

    cols = max(len(ref_stills), len(ai_stills))
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob(f"{prefix}-[0-9][0-9].png"):
        old.unlink()
    pages = []
    for start in range(0, cols, per_page):
        idx = list(range(start, min(cols, start + per_page)))
        height = sum(row[3] + gutter for row in rows)
        sheet = Image.new("RGB", (len(idx) * cell_w, height), (18, 18, 18))
        draw = ImageDraw.Draw(sheet)
        y = 0
        for name, stills, crop, h, row_labels in rows:
            lines_at = [y + gutter + int(h * k) for k in (0.25, 0.5, 0.75)]
            for col, i in enumerate(idx):
                sheet.paste(
                    cell(stills[i] if i < len(stills) else None, crop, h),
                    (col * cell_w, y + gutter),
                )
                label = f"{name}  {row_labels[i]}" if i < len(row_labels) else name
                draw.text((col * cell_w + 4, y + 4), label, fill=(235, 235, 235))
            # The same three heights in every cell of the row: a hip that rises 6 cm moves a
            # head by about 15 px, which the eye only catches against a fixed line.
            for line_y in lines_at:
                draw.line([(0, line_y), (sheet.width, line_y)], fill=(70, 110, 150), width=1)
            y += h + gutter
        path = out_dir / f"{prefix}-{len(pages) + 1:02d}.png"
        sheet.save(path)
        pages.append(path)
    return pages


# ----------------------------------------------------------------------------
# ----------------------------------------------------------------------------
# Judge: a vision pass over the side-by-side sheet
# ----------------------------------------------------------------------------


# Raised whenever what the judge is told changes. Scores made under different versions are
# not comparable: the same take went from 18 to 21 when the judge was told that its two
# steps are mirror images.
JUDGE_VERSION = 3


def judge_facts(scores: dict[str, Any]) -> list[str]:
    """What was measured on the take, in words, for the judge.

    A judge reading 400 px figures called a walk with a 7.7 cm hip bob and a 16 cm foot
    lift "crouched and flat, the swing foot skims": at that size the bob is 18 px. The
    numbers are given so the judge scores how the motion looks, not what it can't resolve.
    """
    names = {
        "stride_cm": "the ankles are at most {ai:g} cm apart along the floor",
        "hip_bob_cm": "the hips rise and fall {ai:g} cm",
        "swing_lift_cm": "the swinging foot's ankle lifts {ai:g} cm",
    }
    mirrored = (
        "the left and right steps are mirror images of each other to within {ai:g} cm, so a "
        "difference between the two steps in the stills comes from the camera angle"
    )
    facts = []
    for key, row in (scores.get("gait") or {}).items():
        if key == "step_mismatch_cm":
            same = row["ai"] <= 2.0  # under 5 px on a 400 px figure
            text = mirrored if same else "the left and right steps differ by up to {ai:g} cm"
            facts.append(text.format(ai=row["ai"]))
            continue
        if key not in names:
            continue
        line = names[key].format(ai=row["ai"])
        if "tutorial" in row:
            line += f" (the tutorial, read off its stills: about {row['tutorial']:g} cm)"
        facts.append(line)
    slides = [s["slide_cm"] for spans in (scores.get("foot_slides") or {}).values() for s in spans]
    if scores.get("in_place_glide_cm_per_frame") is not None:
        # The measured slip, not only the spans over the bar: a 0.94 cm slip under a 1 cm
        # bar was told to the judge as "at most 0 cm".
        worst = max([*slides, float(scores.get("worst_slip_cm") or 0.0)])
        facts.append(f"a planted foot slips at most {worst:g} cm against the steady glide")
    if "loop_closes" in (scores.get("hard_checks") or {}):
        closes = scores["hard_checks"]["loop_closes"]
        facts.append("the last frame matches the first" if closes else "the loop does not close")
    return facts


def judge_prompt(
    task: dict[str, Any],
    sheets: Path | list[Path],
    pairing: dict[str, Any] | None = None,
    facts: list[str] | None = None,
) -> str:
    sheets = [sheets] if isinstance(sheets, (str, Path)) else list(sheets)
    paired = ""
    if pairing and pairing.get("aligned"):
        paired = (
            "This is a loop. The AI row is lined up with the tutorial on the left heel "
            "strike, so a column shows about the same point of the stride in both rows. "
            "The AI row is labelled with its own frame numbers, and its loop wraps around: "
            "the last frame is the same pose as the first."
        )
    elif pairing:
        paired = (
            "This is a loop, and the two rows are lined up only roughly: they may start at "
            "different points of the stride, so do not compare column by column. Judge "
            "each row as a whole cycle. The AI row is labelled with its own frame numbers, "
            "and its loop wraps around: the last frame is the same pose as the first."
        )
    if len(sheets) == 1:
        read = (
            f"Read the image {sheets[0]}. The top row is the tutorial (made by hand by a "
            "professional animator), the bottom row the AI, at matching moments."
        )
    else:
        read = (
            f"Read these {len(sheets)} images, in this order: "
            + ", ".join(str(p) for p in sheets)
            + ". Together they are one shot: time runs left to right and carries on in the "
            "next image. In every image the top row is the tutorial (made by hand by a "
            "professional animator) and the bottom row the AI, at matching moments. Each "
            "row is cropped to its own figure, so the two rows may be framed differently: "
            "judge the poses and the motion, not the framing. Three thin blue lines cross "
            "each row at fixed heights: use them to see how much the head and hips rise and "
            "fall from one still to the next. Read every image before you score."
        )
    return "\n".join(
        [
            RUBRIC.read_text(encoding="utf-8"),
            "",
            f"Task: {task['title']}. Brief: {task['brief'].strip()}",
            read,
            *([paired] if paired else []),
            *(
                [
                    "Measured on the AI take (the stills are too small to show these, so "
                    "take them as given and judge everything else by eye): "
                    + "; ".join(facts)
                    + "."
                ]
                if facts
                else []
            ),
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


def combine_reads(reads: list[dict[str, Any]]) -> dict[str, Any]:
    """One verdict from several reads of the same pages: the middle score on every line.

    One read is not a measurement: the same take scored 14 and 18 on two reads, and 15 then
    18 after a change too small to see. ``totals`` keeps every read's sum so the spread
    stays visible; a difference inside that spread is noise.
    """
    lines: dict[str, Any] = {}
    for key in reads[0].get("scores", {}):
        got = [r["scores"][key] for r in reads if key in r.get("scores", {})]
        row: dict[str, Any] = {}
        for side in ("tutorial", "ai"):
            marks = sorted(g[side] for g in got if side in g)
            if marks:
                row[side] = marks[(len(marks) - 1) // 2]
        whys = [g["why"] for g in got if g.get("why") and g.get("ai") == row.get("ai")]
        if whys:
            row["why"] = whys[0]
        lines[key] = row
    totals = {
        side: [sum(v.get(side, 0) for v in r.get("scores", {}).values()) for r in reads]
        for side in ("tutorial", "ai")
    }
    mid = sorted(range(len(reads)), key=lambda i: totals["ai"][i])[(len(reads) - 1) // 2]
    data = {
        "scores": lines,
        "biggest_gap": reads[mid].get("biggest_gap"),
        "could_you_tell": reads[mid].get("could_you_tell"),
        "ai_total": sum(v.get("ai", 0) for v in lines.values()),
        "tutorial_total": sum(v.get("tutorial", 0) for v in lines.values()),
        "totals": totals,
        "ai_spread": max(totals["ai"]) - min(totals["ai"]),
        "reads": len(reads),
    }
    worse = [k for k, v in lines.items() if v.get("tutorial", 0) - v.get("ai", 0) > 1]
    data["lines_more_than_1_below_tutorial"] = worse
    data["judge_passed"] = bool(lines) and not worse
    return data


def _ask_judge(prompt: str, model: str | None) -> str:
    claude = shutil.which("claude")
    if not claude:
        raise RuntimeError("the claude CLI is not on PATH")
    cmd = [claude, "-p", prompt, "--allowedTools", "Read"]
    if model:
        cmd += ["--model", model]
    return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout


def judge(
    task: dict[str, Any], run_dir: Path, model: str | None = None, repeats: int = 3
) -> dict[str, Any]:
    """The named judge: it is told which row is the tutorial. Kept for comparison only.

    Its 8 to 9 point gap between the tutorial and every walk tried came from the labels
    (see ``judge_blind``, which the CLI runs by default). Reads the pages ``repeats`` times
    and keeps the middle score on every line.
    """
    sheet = run_dir / "side_by_side.png"
    pages = sorted(run_dir.glob("judge_page-*.png"))
    if not pages and not sheet.exists():
        raise FileNotFoundError(f"{sheet} not found: run score first")
    pairing, facts = None, None
    scores = run_dir / "scores.json"
    if scores.exists():
        scored = json.loads(scores.read_text(encoding="utf-8"))
        pairing, facts = scored.get("pairing"), judge_facts(scored)
    prompt = judge_prompt(task, pages or sheet, pairing, facts)
    reads = [parse_judge(_ask_judge(prompt, model)) for _ in range(max(1, repeats))]
    data = combine_reads(reads)
    data["judge_version"] = JUDGE_VERSION
    data["every_read"] = reads
    data["facts_given"] = facts or []
    data["read"] = [p.name for p in (pages or [sheet])]
    (run_dir / "judge.json").write_text(json.dumps(data, indent=1), encoding="utf-8")
    return data


# ----------------------------------------------------------------------------
# Blind judge: the same stills, without saying which row is the tutorial
# ----------------------------------------------------------------------------

RUBRIC_BLIND = Path(__file__).with_name("rubric_blind.md")
# Raised whenever what the blind judge is told changes, like JUDGE_VERSION for the named one.
BLIND_JUDGE_VERSION = 2


def blind_facts(scores: dict[str, Any]) -> dict[str, list[str]]:
    """Measured sizes for both rows, worded the same way, where the task has the tutorial's.

    Only what is known for both: a number given for one row alone would say which row was
    measured inside Cascadeur.
    """
    names = {
        "stride_cm": "the ankles are at most {:g} cm apart along the floor",
        "hip_bob_cm": "the hips rise and fall {:g} cm",
    }
    out: dict[str, list[str]] = {"tutorial": [], "ai": []}
    for key, text in names.items():
        row = (scores.get("gait") or {}).get(key) or {}
        if "tutorial" in row and "ai" in row:
            # Whole centimetres for both: "62" beside "62.1" says which one was read off
            # stills and which was measured in the scene.
            digits = 0 if key == "stride_cm" else 1
            for side in ("tutorial", "ai"):
                out[side].append(text.format(round(float(row[side]), digits)))
    return out


def blind_prompt(
    task: dict[str, Any],
    sheets: list[Path],
    ai_on_top: bool,
    pairing: dict[str, Any] | None = None,
    facts: dict[str, list[str]] | None = None,
) -> str:
    """The judge's prompt with the rows called A and B and nothing that says which is whose."""
    lines = [
        RUBRIC_BLIND.read_text(encoding="utf-8"),
        "",
        # The title only: the brief names the tutorial and the sample character.
        f"The shot: {task['title']}.",
        f"Read these {len(sheets)} image(s), in this order: "
        + ", ".join(str(p) for p in sheets)
        + ". Together they are one shot: time runs left to right and carries on in the next "
        "image. In every image the top row is A and the bottom row is B, at matching "
        "moments, and the columns are numbered. Each row is cropped to its own figure, so "
        "the rows may be framed differently. Three thin blue lines cross each row at fixed "
        "heights: use them to see how much the head and hips rise and fall from one still "
        "to the next. Read every image before you score.",
    ]
    if pairing:
        lined_up = (
            "The rows are lined up on the left heel strike, so a column shows about the same "
            "point of the stride in both."
            if pairing.get("aligned")
            else "The rows are lined up only roughly, so judge each row as a whole cycle."
        )
        lines.append(f"This is a loop: each row wraps around to its first pose. {lined_up}")
    top, bottom = ("ai", "tutorial") if ai_on_top else ("tutorial", "ai")
    for row, side in (("A", top), ("B", bottom)):
        if facts and facts.get(side):
            lines.append(
                f"Measured on row {row} (the stills are too small to show it): "
                + "; ".join(facts[side])
                + "."
            )
    lines.append("Answer with only the JSON object described above.")
    return "\n".join(lines)


def parse_blind(text: str, ai_on_top: bool) -> dict[str, Any]:
    """One blind read, with A and B turned back into ``tutorial`` and ``ai``."""
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("the judge did not return JSON")
    raw = json.loads(m.group(0))
    ai_row, ref_row = ("a", "b") if ai_on_top else ("b", "a")
    scores = {}
    for line, v in (raw.get("scores") or {}).items():
        row = {"tutorial": v.get(ref_row), "ai": v.get(ai_row)}
        scores[line] = {k: x for k, x in row.items() if x is not None}
        if v.get("why"):
            scores[line]["why"] = f"(A = {'AI' if ai_on_top else 'tutorial'}) {v['why']}"

    def whose(answer: Any) -> str:
        first = str(answer or "").strip().lower()
        for word, row in (("both", "both"), ("neither", "neither"), ("equal", "equal")):
            if first.startswith(word):
                return row
        if first[:1] in ("a", "b") and not first[1:2].isalpha():
            return "ai" if first[:1] == ai_row else "tutorial"
        return "can't tell"

    return {
        "scores": scores,
        "ai_row": ai_row.upper(),
        "better": whose(raw.get("better_row")),
        "called_hand_made": whose(raw.get("hand_made")),
        "hand_made_why": raw.get("hand_made"),
        "biggest_gap": raw.get("biggest_gap"),
    }


# Two identical rows scored 18 to 21 from read to read, so a gap under this many points
# between the tutorial and the take is read as level.
LEVEL_POINTS = 2.0


def split_row_position(gaps: list[float], ai_rows: list[str]) -> dict[str, Any]:
    """Split the tutorial-minus-AI gaps into the motion's share and the row position's.

    Live on Opus (2026-12-02), the bottom row won every read of three takes: AI at the
    bottom, AI better; AI on top, tutorial better. With the AI at the bottom a read's gap is
    ``content - bonus``, on top ``content + bonus``, so the two orders' means give both.
    ``row_position_points`` is what the bottom row gains for being at the bottom; when it is
    larger than the content gap, the verdict says the reads cannot tell the rows apart.
    """
    top = [g for g, row in zip(gaps, ai_rows) if row == "A"]
    bottom = [g for g, row in zip(gaps, ai_rows) if row == "B"]
    if not top or not bottom:
        return {"content_gap": None, "row_position_points": None, "verdict": "one order only"}
    mean_top, mean_bottom = sum(top) / len(top), sum(bottom) / len(bottom)
    content = (mean_top + mean_bottom) / 2
    position = (mean_top - mean_bottom) / 2
    if abs(content) < LEVEL_POINTS:
        verdict = "level"
    else:
        verdict = "tutorial ahead" if content > 0 else "AI ahead"
    if abs(position) > abs(content):
        verdict += f" (the row position moves the score more, by {abs(position):g} points)"
    return {
        "content_gap": round(content, 2),
        "row_position_points": round(position, 2),
        "verdict": verdict,
    }


def judge_blind(
    task: dict[str, Any], run_dir: Path, model: str | None = None, repeats: int = 4
) -> dict[str, Any]:
    """Judge the take against the tutorial without telling the judge which row is which.

    This is the judge to trust. The named judge is told the top row is a professional's
    and the bottom an AI's, and its rubric's example scores the tutorial higher: live, the
    tutorial scored 28 to 30 named and 16 to 19 blind next to the same two walks, the walks
    19 to 21 named and 17 blind, and the tutorial beside a copy of itself 19 and 19. Here
    the same stills are rows A and B, with the AI on top in every second read, and each
    row gets a score. A gap that is still there blind is in the motion.
    The figures still differ (the tutorial's stills are video frames of its own character),
    so the judge may recognise the rows: ``called_hand_made`` says how often it picked
    which. Writes ``judge_blind.json``; ``judge.json`` is left alone.
    """
    scores_file = run_dir / "scores.json"
    scored = json.loads(scores_file.read_text(encoding="utf-8")) if scores_file.exists() else {}
    inputs = scored.get("judge_inputs")
    if not inputs:
        raise FileNotFoundError(
            "this run has no judge_inputs in scores.json: run score again, then judge --blind"
        )
    not_comparable = (task.get("reference") or {}).get("not_judged")
    if not_comparable:
        raise ValueError(
            f"{task.get('id', 'this task')} is not judged against its tutorial: {not_comparable} "
            "The hard checks and the match against the tutorial's motion stand."
        )
    ref = [Path(p) for p in inputs["ref_stills"]]
    ai = [Path(p) if p else None for p in inputs["ai_stills"]]
    columns = [str(i + 1) for i in range(max(len(ref), len(ai)))]
    facts = blind_facts(scored)
    reads = []
    for i in range(max(1, repeats)):
        ai_on_top = i % 2 == 1
        pages = judge_pages(
            ref,
            ai,
            run_dir,
            columns,
            names=("A", "B"),
            # the file name is in the prompt: it must not say who is on top
            prefix="judge_blind-order2" if ai_on_top else "judge_blind-order1",
            ai_on_top=ai_on_top,
        )
        prompt = blind_prompt(task, pages, ai_on_top, scored.get("pairing"), facts)
        reads.append(parse_blind(_ask_judge(prompt, model), ai_on_top))
    data = combine_reads(reads)
    data["judge_version"] = f"blind-{BLIND_JUDGE_VERSION}"
    # Reads differ from one another by more than the rows do (identical rows scored 18 to
    # 21 across four reads, and the same within each read), so the gap is taken inside
    # each read and then averaged.
    gaps = [t - a for t, a in zip(data["totals"]["tutorial"], data["totals"]["ai"])]
    data["gap_per_read"] = gaps
    data["mean_gap"] = round(sum(gaps) / len(gaps), 2)
    data.update(split_row_position(gaps, [r["ai_row"] for r in reads]))
    data["better"] = [r["better"] for r in reads]
    bottom = ["tutorial" if r["ai_row"] == "A" else "ai" for r in reads]
    data["better_was_bottom_row"] = sum(b == w for b, w in zip(data["better"], bottom))
    data["called_hand_made"] = [r["called_hand_made"] for r in reads]
    data["every_read"] = reads
    data["facts_given"] = facts
    data.pop("could_you_tell", None)
    (run_dir / "judge_blind.json").write_text(json.dumps(data, indent=1), encoding="utf-8")
    return data
