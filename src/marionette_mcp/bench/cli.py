"""``marionette-bench``: run the tutorial benchmark on this PC (Cascadeur must be open)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from marionette_mcp import bench


def _run_dir(task: dict, given: str | None) -> Path:
    if given:
        return Path(given)
    return bench.new_run_dir(task["id"])


def _parity(only: list[str] | None, given: str | None) -> int:
    from marionette_mcp.bench import parity

    run_dir = Path(given) if given else bench.new_run_dir("parity")
    results = parity.run_parity(run_dir, only)
    (run_dir / "parity.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    for r in results:
        why = f"  ({r['why']})" if r.get("why") else ""
        print(f"{r['id']}  {r['status']:13} {r['check']}{why}")
    passed = sum(r["status"] == "pass" for r in results)
    counted = sum(r["status"] != "skipped" for r in results)
    print(f"{passed}/{counted} pass ({len(results) - counted} skipped). {run_dir / 'parity.json'}")
    return 0


def _utf8_console() -> None:
    """Reports hold sparkline characters a Windows cp1252 console cannot print.

    The first live run crashed on ``print(report)`` after scoring, which skipped the judge.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):  # not a text stream we can change
            pass


def _judge(args, task, run_dir):
    """The blind judge unless ``--named``: rows A and B, the AI on top in every second read."""
    reason = (task.get("reference") or {}).get("not_judged")
    if reason:  # a run of this task ends with its hard checks, not with a traceback
        return {"not_judged": reason}
    if args.named:
        return bench.judge(task, run_dir, args.model, args.judge_reads)
    # An even number of reads, so each row is on top as often as the other.
    return bench.judge_blind(task, run_dir, args.model, args.judge_reads + args.judge_reads % 2)


def main(argv: list[str] | None = None) -> int:
    _utf8_console()
    ap = argparse.ArgumentParser(prog="marionette-bench", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="list tasks and what is still TODO in each")
    for name, text in (
        ("prepare", "download the tutorial, cut and digest its source and result clips"),
        ("run", "let a headless Claude animate the task (then score it)"),
        ("score", "score an existing run directory"),
        ("judge", "vision-judge an existing run's side-by-side sheet"),
    ):
        p = sub.add_parser(name, help=text)
        p.add_argument("task")
        if name != "prepare":
            p.add_argument("--run-dir")
        if name in ("run", "judge"):
            p.add_argument("--model")
            p.add_argument(
                "--judge-reads",
                type=int,
                default=3,
                help="how many times the judge reads the pages; the middle score is kept",
            )
        if name in ("run", "judge"):
            p.add_argument(
                "--named",
                action="store_true",
                help="the old judge, which is told which row is the tutorial. Its gap came "
                "from the labels; kept for comparison (writes judge.json)",
            )
        if name == "judge":
            p.add_argument("--blind", action="store_true", help="the default; kept as a flag")
        if name == "run":
            p.add_argument("--max-turns", type=int, default=200)
            p.add_argument("--no-score", action="store_true")
            p.add_argument("--judge", action="store_true")
    p = sub.add_parser("parity", help="single-capability checks T1-T8 from the tutorials")
    p.add_argument("--only", nargs="*", help="check IDs to run, e.g. T3 T4")
    p.add_argument("--run-dir")
    args = ap.parse_args(argv)

    if args.cmd == "parity":
        return _parity(args.only, args.run_dir)
    if args.cmd == "list":
        for name in bench.task_paths():
            task = bench.load_task(name)
            todo = bench.todo_fields(task)
            ready = "ready" if not todo else f"TODO: {', '.join(todo)}"
            print(f"{name:20} {task['title']}  [{ready}]")
        return 0
    task = bench.load_task(args.task)
    if args.cmd == "prepare":
        print(json.dumps(bench.prepare(task), indent=1))
        return 0
    run_dir = _run_dir(task, getattr(args, "run_dir", None))
    if args.cmd == "run":
        print(json.dumps(bench.run_agent(task, run_dir, args.model, args.max_turns), indent=1))
        if not args.no_score:
            bench.score(task, run_dir)
            print((run_dir / "report.md").read_text(encoding="utf-8"))
        if args.judge:
            print(json.dumps(_judge(args, task, run_dir), indent=1))
        print(f"Run folder: {run_dir}")
        return 0
    if args.cmd == "score":
        bench.score(task, run_dir)
        print((run_dir / "report.md").read_text(encoding="utf-8"))
        return 0
    if args.cmd == "judge":
        print(json.dumps(_judge(args, task, run_dir), indent=1))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
