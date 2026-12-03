"""Tutorial-parity checks: can the MCP do, by script, what a tutorial step does by hand?

The tutorial tasks judge a whole animation. These checks judge single capabilities, each
taken from a step in Cascadeur's own documentation or tutorials, with a pass bar in
numbers. Each one runs on a fresh copy of the Cascy sample (61 frames, frame 30 edited)
and closes its tab afterwards. ``marionette-bench parity`` runs them all.

Each line: what a person gets by hand, then the pass bar.

T1 and T2 pose by `drag_controller` (a synthetic viewport drag; Cascadeur can be behind
other windows) and fall back to setting the point directly; `posed_by` says which.

T1 reach: drag the hand up 30 cm; shoulder and chest follow, feet stay.
   Hand within 1 cm of target, clavicle and chest each move 2+ cm, feet under 1 cm.
T2 crouch: drag the pelvis down 25 cm; hips hinge, knees bend, feet stay.
   Pelvis within 3 cm of where it was dragged (straight down, not off to one side), feet
   under 1 cm, chest leans 5+ cm further forward, knees at most 10 cm past the toe tips.
T3 grounded physics: planted feet as fulcrums, AutoPhysics snapped.
   Full physics pass recorded, planted feet move under 0.5 cm, CoM over the feet.
T4 jump arc: the airborne centre of mass follows a parabola.
   CoM over the airborne frames within 2 cm of a fitted parabola.
T5 two-pose in-between: standing, and the same pose 40 cm ahead, become a step.
   Keys unchanged within 1 cm, a foot lifts 3+ cm (no slide), one foot always within 3 cm
   of the floor (no jump), pelvis within 15 cm below and 8 cm above standing height.
T6 penetration cleaning: limbs pushed out of the floor.
   No hand, foot, head or pelvis point below the floor afterwards.
T7 unbaking: a baked clip becomes keys. Needs a Cascadeur sign-in; skipped signed out.
T8 video mocap: a video becomes a rough animation. Needs a sign-in and a 787 MB download;
   skipped signed out.

Signing in to Cascadeur is optional and this setup runs signed out, so T7 and T8 are
skipped, not failed: they are outside what the MCP is asked to do.

Status on Cascadeur 2026.2.3 (2026-12-02): T1 and T2 fail because AutoPosing can't be
driven from a script; T3 and T6 pass; T4 fails (8.2 cm off a parabola); T5 failed in its
first form, whose end key was a broken pose that the in-betweening answered with a jump, and
was rewritten around a sound end pose; T7 and T8 are skipped (signed out).
"""

from __future__ import annotations

import math
import os
import shutil
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

FRAMES = 61
EDIT = 30


def _srv():
    from marionette_mcp import server

    return server


def _pt():
    from marionette_mcp import pipeline_tools

    return pipeline_tools


def find_point(names: list[str], *parts: str) -> str | None:
    """The first MainPoint whose lowercase name contains every part (``"hand", "_r"``)."""
    from marionette_mcp.digest import is_main_point

    for name in names:
        low = name.lower()
        if is_main_point(name) and all(p in low for p in parts):
            return name
    return None


def _close_tab(name: str, path: Path, show: str | None = None) -> dict:
    """Close the check's own tab (matched by name or file), never any other.

    The check's tab is the visible one, and removing the visible tab from a script crashes
    Cascadeur, so ``server.close_tab`` shows ``show`` (the tab that was up before) first.
    """
    return _srv().close_tab(name=name, path=str(path), show=show)


class Scene:
    """A fresh 61-frame copy of the sample, pinned, closed again on exit."""

    def __init__(self, sample: Path, run_dir: Path, check_id: str):
        # "T1", the check's own word and the time: parity-T1-reach-004112.casc. The time
        # keeps two runs apart: tabs are found by name, and a tab left open by an earlier
        # run with the same name made use_scene match two scenes.
        word = CHECKS[check_id][0].split(":")[0].replace(" ", "-") if check_id in CHECKS else ""
        stamp = time.strftime("%H%M%S")
        self.path = run_dir / f"parity-{check_id}{'-' + word if word else ''}-{stamp}.casc"
        shutil.copy2(sample, self.path)
        self.tab: str | None = None
        self.was_visible: str | None = None

    def __enter__(self) -> Scene:
        srv, pt = _srv(), _pt()
        self.was_visible = srv.open_tabs().get("visible")
        srv.load_scene(str(self.path))
        self.tab = srv.get_scene_info().get("scene_name") or self.path.name
        pt.use_scene(self.tab)
        self.names = [o["name"] for o in pt._scall("objects_list")["objects"] if o.get("name")]
        self.pelvis = find_point(self.names, "pelvis")
        if self.pelvis:
            p = self.pos([self.pelvis], 0)[self.pelvis]
            srv.set_controller_position(self.pelvis, FRAMES - 1, *p)
        return self

    def __exit__(self, *exc: Any) -> None:
        try:
            _srv().save_scene(str(self.path))
            _pt().use_scene(None)
            if self.tab:
                _close_tab(self.tab, self.path, show=self.was_visible)
        except Exception:  # pragma: no cover - cleanup must not hide the check's result
            pass

    def pos(self, points: list[str], frame: int) -> dict[str, list[float]]:
        tracks = _pt()._sample(points, frame, frame, 1)
        return {p: tracks[p][0] for p in points}

    def track(self, points: list[str], a: int = 0, b: int = FRAMES - 1) -> dict[str, list]:
        return _pt()._sample(points, a, b, 1)


def _moved(before: dict[str, list[float]], after: dict[str, list[float]]) -> dict[str, float]:
    return {k: round(math.dist(before[k], after[k]), 2) for k in before}


def _need(scene: Scene, spec: dict[str, tuple[str, ...]]) -> dict[str, str]:
    found = {key: find_point(scene.names, *parts) for key, parts in spec.items()}
    missing = [k for k, v in found.items() if v is None]
    if missing:
        raise LookupError(f"rig points not found: {missing}")
    return found  # type: ignore[return-value]


def _pose_point(name: str, target: list[float]) -> str:
    """Move ``name`` to ``target`` on the edit frame the way an animator would: by a drag.

    When the drag cannot run (a minimised window, a controller that will not select), the point is
    set directly, which is the route that leaves the body behind, and the reply says why.
    """
    _srv().set_current_frame(EDIT)
    why = "drag_controller is not available"
    drag = getattr(_pt(), "drag_controller", None)
    if drag is not None:
        out = drag(name, to=list(target), frame=EDIT, tolerance_cm=1.0)
        if out.get("dragged"):
            return "drag_controller"
        why = str(out.get("why"))
    _srv().set_controller_position(name, EDIT, *target)
    _srv().run_autoposing()
    return f"set_controller_position ({why})"


def check_reach(scene: Scene) -> dict[str, Any]:
    p = _need(
        scene,
        {
            "hand": ("hand", "_r"),
            "clavicle": ("clavicle", "_r"),
            "chest": ("chest",),
            "foot_l": ("foot", "_l"),
            "foot_r": ("foot", "_r"),
        },
    )
    pts = list(p.values())
    before = scene.pos(pts, EDIT)
    target = [before[p["hand"]][0], before[p["hand"]][1] + 30.0, before[p["hand"]][2]]
    how = _pose_point(p["hand"], target)
    after = scene.pos(pts, EDIT)
    moved = _moved(before, after)
    hand_err = round(math.dist(after[p["hand"]], target), 2)
    passed = (
        hand_err <= 1.0
        and moved[p["clavicle"]] >= 2.0
        and moved[p["chest"]] >= 2.0
        and max(moved[p["foot_l"]], moved[p["foot_r"]]) < 1.0
    )
    measured = {"hand_error_cm": hand_err, "moved_cm": moved, "posed_by": how}
    return {"passed": passed, "measured": measured}


def check_crouch(scene: Scene) -> dict[str, Any]:
    p = _need(
        scene,
        {
            "chest": ("chest",),
            "foot_l": ("foot", "_l"),
            "foot_r": ("foot", "_r"),
            "calf_l": ("calf", "_l"),
            "toe_l": ("toe", "_l"),
        },
    )
    pts = [scene.pelvis, *p.values()]
    before = scene.pos(pts, EDIT)
    pel = before[scene.pelvis]
    goal = [pel[0], pel[1] - 25.0, pel[2]]
    how = _pose_point(scene.pelvis, goal)
    after = scene.pos(pts, EDIT)
    pelvis_error = math.dist(after[scene.pelvis], goal)
    moved = _moved(before, after)
    lean_before = before[p["chest"]][2] - before[scene.pelvis][2]
    lean_after = after[p["chest"]][2] - after[scene.pelvis][2]
    # toe_MainPoint is the ball of the foot, not the end of the toes. Measured on Cascy:
    # ankle to toe point 14.6 cm along the foot, ankle to shoe tip 21.6 cm (1.48 times).
    ankle_z, ball_z = after[p["foot_l"]][2], after[p["toe_l"]][2]
    toe_tip_z = ankle_z + TOE_TIP_RATIO * (ball_z - ankle_z)
    knee_past_toe = after[p["calf_l"]][2] - toe_tip_z
    feet = max(moved[p["foot_l"]], moved[p["foot_r"]])
    passed = (
        pelvis_error <= 3.0
        and feet < 1.0
        and lean_after - lean_before >= 5.0
        and knee_past_toe <= 10.0
    )
    return {
        "passed": passed,
        "measured": {
            "pelvis_error_cm": round(pelvis_error, 2),
            "feet_moved_cm": feet,
            "chest_lean_gain_cm": round(lean_after - lean_before, 2),
            "knee_past_toe_cm": round(knee_past_toe, 2),
            "knee_past_ball_of_foot_cm": round(after[p["calf_l"]][2] - ball_z, 2),
            "moved_cm": moved,
            "posed_by": how,
        },
    }


def check_grounded_physics(scene: Scene) -> dict[str, Any]:
    from marionette_mcp import pass_ledger, rig_tools

    p = _need(scene, {"foot_l": ("foot", "_l"), "foot_r": ("foot", "_r")})
    com = next((n for n in scene.names if n.lower() == "center of mass"), None)
    span = [[0, FRAMES - 1]]
    rig_tools.setup_contacts({p["foot_l"]: span, p["foot_r"]: span})
    before = scene.track([p["foot_l"], p["foot_r"]])
    report = _pt().physics_pass([p["foot_l"], p["foot_r"]], 0, FRAMES - 1)
    after = scene.track([p["foot_l"], p["foot_r"], *([com] if com else [])])
    slide = max(
        math.dist(a, b) for k in (p["foot_l"], p["foot_r"]) for a, b in zip(before[k], after[k])
    )
    inside = None
    if com:
        xs = [q[0] for k in (p["foot_l"], p["foot_r"]) for q in after[k]]
        zs = [q[2] for k in (p["foot_l"], p["foot_r"]) for q in after[k]]
        inside = all(
            min(xs) - 5 <= c[0] <= max(xs) + 5 and min(zs) - 15 <= c[2] <= max(zs) + 15
            for c in after[com]
        )
    done = "physics" not in pass_ledger.status(_pt().scene_key()).get("missing", {})
    passed = bool(report.get("counts_as_physics_pass")) and slide < 0.5 and inside is not False
    return {
        "passed": passed and done,
        "measured": {
            "counts_as_physics_pass": report.get("counts_as_physics_pass"),
            "ledger_physics_done": done,
            "planted_feet_moved_cm": round(slide, 2),
            "com_over_feet": inside,
            "steps": [
                {k: s.get(k) for k in ("step", "ran", "toggles", "recovered")}
                for s in report["steps"]
            ],
        },
    }


def parabola_error(heights: list[float]) -> float:
    """Largest distance (cm) from the best-fit parabola through ``heights``."""
    n = len(heights)
    if n < 3:
        return 0.0
    import numpy as np

    t = np.arange(n, dtype=float)
    coeffs = np.polyfit(t, np.asarray(heights, dtype=float), 2)
    return float(np.max(np.abs(np.polyval(coeffs, t) - heights)))


def check_jump_arc(scene: Scene) -> dict[str, Any]:
    from marionette_mcp import rig_tools

    p = _need(scene, {"foot_l": ("foot", "_l"), "foot_r": ("foot", "_r")})
    com = next((n for n in scene.names if n.lower() == "center of mass"), scene.pelvis)
    lift = {20: 0.0, 30: 35.0, 40: 0.0}
    for frame, up in lift.items():
        for name in (scene.pelvis, p["foot_l"], p["foot_r"]):
            base = scene.pos([name], 0)[name]
            _srv().set_controller_position(name, frame, base[0], base[1] + up, base[2])
    rig_tools.setup_contacts({p["foot_l"]: [[0, 21], [39, 60]], p["foot_r"]: [[0, 21], [39, 60]]})
    _pt().physics_pass([com], 0, FRAMES - 1)
    heights = [q[1] for q in scene.track([com], 23, 37)[com]]
    err = round(parabola_error(heights), 2)
    return {"passed": err <= 2.0, "measured": {"parabola_error_cm": err, "airborne": [23, 37]}}


TOE_TIP_RATIO = 1.48  # ankle-to-toe-tip over ankle-to-toe-point, measured on Cascy
STEP_CM = 40.0


def inbetween_verdict(
    track: dict[str, list], before: dict[str, list], ends: dict[str, tuple], names: dict[str, str]
) -> dict[str, Any]:
    """Score a stand-to-stand move 40 cm forward: the keys hold, and the body steps there.

    A person gets from one standing pose to the same pose 40 cm ahead by stepping. Plain
    interpolation slides both feet along the floor; the first version of this check keyed a
    broken end pose (four points moved, the rest left behind) and Cascadeur's in-betweening
    answered with a jump. So: the keys must hold, a foot must lift, one foot must stay near
    the floor on every frame, and the pelvis must stay near standing height.
    """
    key_drift = max(
        max(math.dist(track[k][0], ends[k][0]), math.dist(track[k][-1], ends[k][1])) for k in ends
    )
    changed = max(math.dist(track[k][i], before[k][i]) for k in track for i in range(len(track[k])))
    feet = [names["foot_l"], names["foot_r"]]
    floor = min(ends[f][0][1] for f in feet)
    lift = max(q[1] for f in feet for q in track[f]) - floor
    frames = range(len(track[feet[0]]))
    highest_low_foot = max(min(track[f][i][1] for f in feet) for i in frames) - floor
    pelvis0 = ends[names["pelvis"]][0][1]
    pelvis = [q[1] for q in track[names["pelvis"]]]
    measured = {
        "key_drift_cm": round(key_drift, 2),
        "changed_by_inbetweening_cm": round(changed, 2),
        "foot_lift_cm": round(lift, 2),
        "both_feet_off_floor_cm": round(highest_low_foot, 2),
        "pelvis_drop_cm": round(pelvis0 - min(pelvis), 2),
        "pelvis_rise_cm": round(max(pelvis) - pelvis0, 2),
    }
    passed = (
        key_drift <= 1.0
        and changed >= 0.5
        and lift >= 3.0  # it steps instead of sliding
        and highest_low_foot <= 3.0  # and it does not jump
        and measured["pelvis_drop_cm"] <= 15.0
        and measured["pelvis_rise_cm"] <= 8.0
    )
    return {"passed": passed, "measured": measured}


def check_inbetween(scene: Scene) -> dict[str, Any]:
    from marionette_mcp import rig_tools

    p = _need(scene, {"foot_l": ("foot", "_l"), "foot_r": ("foot", "_r")})
    names = {"pelvis": scene.pelvis, **p}
    # The end key is the whole start pose moved forward: every controller point, so the
    # pose itself stays a sound standing pose.
    rest = _pt().get_rig_rest(frame=0)["points"]
    last = FRAMES - 1
    start_all = {name: list(v[1:4]) for name, v in rest.items() if v[0] != "Joint"}
    end_all = {name: [q[0], q[1], q[2] + STEP_CM] for name, q in start_all.items()}
    _pt().set_pose_keys({"0": start_all, str(last): end_all}, interpolation="LINEAR")
    watched = list(names.values())
    ends = {k: (start_all[k], end_all[k]) for k in watched}
    before = scene.track(watched)
    _pt().select_interval(0, last)
    run = rig_tools.run_action("View.Inbetweening_Run", wait_sec=5.0)
    out = inbetween_verdict(scene.track(watched), before, ends, names)
    out["measured"]["log"] = [line for line in run.get("log", []) if "nbetween" in line][-3:]
    return out


def check_penetration(scene: Scene) -> dict[str, Any]:
    p = _need(scene, {"hand": ("hand", "_r")})
    h = scene.pos([p["hand"]], EDIT)[p["hand"]]
    _srv().set_controller_position(p["hand"], EDIT, h[0], -10.0, h[2])
    _pt().physics_pass([p["hand"]], 0, FRAMES - 1, steps=["collision_cleaning"])
    extra = [find_point(scene.names, *parts) for parts in (("foot", "_l"), ("foot", "_r"))]
    extra.append(find_point(scene.names, "head"))
    checked = [n for n in (p["hand"], scene.pelvis, *extra) if n]
    lows = {k: round(min(q[1] for q in v), 2) for k, v in scene.track(checked).items()}
    return {"passed": all(v >= -0.5 for v in lows.values()), "measured": {"lowest_cm": lows}}


NEEDS_SIGN_IN = "needs a Cascadeur sign-in, which this setup doesn't use"


def _signed_in() -> bool:
    return bool(_pt().cascadeur_preflight().get("signed_in"))


CHECKS: dict[str, tuple[str, Callable[[Scene], dict[str, Any]] | None]] = {
    "T1": ("reach: drag the hand up 30 cm, the body follows", check_reach),
    "T2": ("crouch: drag the pelvis down 25 cm, hips hinge", check_crouch),
    "T3": ("grounded physics: fulcrum feet, AutoPhysics snapped", check_grounded_physics),
    "T4": ("jump arc: airborne CoM follows a parabola", check_jump_arc),
    "T5": ("two-pose in-between: a step forward, not a slide or a jump", check_inbetween),
    "T6": ("penetration cleaning: limbs out of the floor", check_penetration),
    "T7": ("unbaking: a baked clip becomes keys", None),
    "T8": ("video mocap: a video becomes an animation", None),
}


def run_parity(run_dir: Path, only: list[str] | None = None) -> list[dict[str, Any]]:
    """Run the checks (all, or the IDs in ``only``) and return one result per check.

    Each result has ``status``: pass, fail, error (the check itself broke; ``why`` says
    how), skipped (needs a Cascadeur sign-in, which is optional) or not automated.
    """
    from marionette_mcp import bench

    sample = bench.find_scene("samples/Cascy.casc")
    run_dir.mkdir(parents=True, exist_ok=True)
    # The checks' own ledger, and no autosave: each Scene saves its copy on exit.
    os.environ.setdefault("MARIONETTE_LEDGER", str(run_dir / "pass-ledger.json"))
    os.environ.setdefault("MARIONETTE_AUTOSAVE", "0")
    # Each check opens its own copy (about 0.6 GB a tab). The careful close (one hidden tab
    # per call) held 12 of 12 times live, so parity closes its own tabs unless told not to.
    os.environ.setdefault("MARIONETTE_CLOSE_TABS", "1")
    results = []
    for cid, (name, fn) in CHECKS.items():
        if only and cid not in only:
            continue
        started = time.time()
        entry: dict[str, Any] = {"id": cid, "check": name}
        try:
            if fn is None:
                signed_in = _signed_in()
                entry["status"] = "not automated" if signed_in else "skipped"
                entry["why"] = "needs a supervised run" if signed_in else NEEDS_SIGN_IN
            else:
                with Scene(sample, run_dir, cid) as scene:
                    out = fn(scene)
                entry["status"] = "pass" if out.pop("passed") else "fail"
                entry.update(out)
        except Exception as exc:
            entry["status"] = "error"
            entry["why"] = f"{type(exc).__name__}: {exc}"
        entry["seconds"] = round(time.time() - started, 1)
        results.append(entry)
    return results
