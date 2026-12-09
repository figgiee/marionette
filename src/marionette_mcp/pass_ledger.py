"""Which parts of a full Cascadeur pass have run on each scene since its animation last changed.

A take is not done when its keys look right in one view. Brandon's standing rule is that
every take and every edit of a library clip goes through contacts, AutoPhysics with
collision cleaning, and a floor and weapon check before it leaves Cascadeur. This ledger
records those steps per scene, and the export tools refuse to run until they are newer
than the last edit (or the caller states why one is skipped, which the reply repeats).

The ledger is a small JSON file so it survives MCP server restarts:
``%LOCALAPPDATA%\\marionette\\pass-ledger.json`` (override with ``MARIONETTE_LEDGER``).
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

# Commands that change a take's animation. exec_csc counts because it can do anything;
# tools that run in-app code only to read or export pass ``_ledger_edit=False``, and so does
# physics_pass (it is the step being recorded; take_audit must then be newer than it).
EDIT_COMMANDS = frozenset(
    {
        "autophysics_run",
        "autopose_run",
        "bake_range",
        "behaviour_set",
        "call_action",
        "controller_scale_set",
        "exec_csc",
        "fbx_import",
        "fulcrum_spans_set",
        "glb_import",
        "interpolation_set",
        "keyframe_add",
        "keyframe_remove",
        "keyframe_set",
        "keys_add",
        "layer_add",
        "layer_delete",
        "local_rotation_keys_set",
        "object_delete",
        "object_duplicate",
        "object_duplicate_finish",
        "pose_keys_set",
        "redo",
        "undo",
    }
)

REQUIRED = {
    "contacts": "setup_contacts (pin planted feet and loaded hands with fulcrums)",
    "physics": "physics_pass with autophysics_on, autophysics_snap and collision_cleaning",
    "audit": "take_audit (floor penetration of feet, hands and the weapon, sliding contacts, "
    "hold-then-jump keys, unkeyed last frame)",
}


def enabled() -> bool:
    return os.environ.get("MARIONETTE_LEDGER", "").lower() not in ("off", "0", "false")


def _path() -> Path:
    env = os.environ.get("MARIONETTE_LEDGER")
    if env:
        return Path(env)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "marionette" / "pass-ledger.json"


def _load() -> dict[str, Any]:
    try:
        return json.loads(_path().read_text())
    except Exception:
        return {}


def _save(data: dict[str, Any]) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=1))


def mark(scene: str | None, step: str, detail: Any = None) -> None:
    """Record ``step`` (``edited``, ``contacts``, ``physics``, ``audit``) for ``scene`` now."""
    if not scene or not enabled():
        return
    data = _load()
    entry = data.setdefault(scene, {})
    if step == "contacts":
        detail = _contacts_detail(entry, detail)
    entry[step] = {"at": time.time(), "detail": detail}
    _save(data)


def _contacts_detail(entry: dict[str, Any], detail: Any) -> Any:
    """Keep track of which points have contacts, and which were set since the last edit.

    An edit makes every contact stale, so all of them have to be set again. One call for
    one foot used to mark the whole step current (live, 2026-12-03). The record keeps:

    - ``active``: the points that have a contact. A call adds the points it sets and
      removes the ones it releases (an empty span list). It outlives edits, so a second
      edit does not make the gate forget what a first one left owing.
    - ``points``: the points set or released since the last edit, over one call or several.

    ``status`` reports the step as missing while a point in ``active`` is not in ``points``.
    ``in_scene``, when the caller gives it, drops points the open scene does not have: a
    record can outlive its rig (another file saved at the same path, a rig that spells
    its points differently), and such a point could never be set again.
    """
    if not isinstance(detail, dict) or "points" not in detail:
        return detail
    called = set(detail.get("points") or [])
    released = set(detail.get("released") or [])
    before = entry.get("contacts") or {}
    old = before.get("detail") if isinstance(before.get("detail"), dict) else {}
    edited = entry.get("edited", {}).get("at", 0.0)
    same_round = bool(before) and before.get("at", 0.0) >= edited
    points = called | (set(old.get("points") or []) if same_round else set())
    # A record written before ``active`` existed: every point it lists had a contact.
    active = set(old.get("active", old.get("points") or []))
    active = (active | called) - released
    if detail.get("in_scene") is not None:
        active &= set(detail["in_scene"])
    return {"points": sorted(points), "active": sorted(active)}


def rename(old: str | None, new: str | None) -> bool:
    """Carry a scene's record to its new key after a save-as; the newer step wins on a clash."""
    if not old or not new or old == new or not enabled():
        return False
    data = _load()
    entry = data.pop(old, None)
    if not entry:
        return False
    kept = data.setdefault(new, {})
    for step, rec in entry.items():
        if step not in kept or kept[step].get("at", 0.0) < rec.get("at", 0.0):
            kept[step] = rec
    _save(data)
    return True


def _contacts_left_out(rec: dict[str, Any]) -> list[str]:
    """Points that have a contact and have not been set again since the last edit."""
    detail = rec.get("detail") if isinstance(rec.get("detail"), dict) else {}
    return sorted(set(detail.get("active") or []) - set(detail.get("points") or []))


def status(scene: str | None) -> dict[str, Any]:
    """What is missing for ``scene``: each required step must be newer than the last edit."""
    entry = _load().get(scene or "", {})
    edited = entry.get("edited", {}).get("at", 0.0)
    missing = {}
    inputs = max(
        edited,
        entry.get("contacts", {}).get("at", 0.0),
        entry.get("physics_inputs", {}).get("at", 0.0),
    )
    for step, why in REQUIRED.items():
        rec = entry.get(step)
        if not rec:
            missing[step] = f"never run: {why}"
        elif rec["at"] < edited:
            missing[step] = f"older than the last edit: run {why} again"
        elif step == "contacts" and _contacts_left_out(rec):
            done = ", ".join((rec.get("detail") or {}).get("points") or []) or "no point"
            missing[step] = (
                f"set again for {done} only since the last edit; "
                f"{', '.join(_contacts_left_out(rec))} had contacts before it too. Run "
                "setup_contacts for those as well (give a point an empty span list if it no "
                "longer touches anything)"
            )
        elif step == "physics" and rec["at"] < inputs:
            missing[step] = f"older than the latest contacts or physics settings: run {why} again"
        elif step == "audit" and rec["at"] < entry.get("physics", {}).get("at", 0.0):
            missing[step] = "older than the physics pass: run take_audit on the result"
        elif step == "audit" and rec["at"] < entry.get("contacts", {}).get("at", 0.0):
            missing[step] = "older than the latest contacts: run the physics pass, then take_audit"
        elif step == "audit" and not (rec.get("detail") or {}).get("passed"):
            missing[step] = "the last take_audit found problems; fix them and run it again"
        elif step == "physics" and not (rec.get("detail") or {}).get("complete"):
            missing[step] = f"incomplete: {why}"
    return {"scene": scene, "missing": missing, "ready": not missing, "steps": entry}


def gate(scene: str | None, skip_reason: str | None) -> dict[str, Any]:
    """Raise unless the full pass is current, or return the override record."""
    if not enabled():
        return {"pass_gate": "ledger off (MARIONETTE_LEDGER=off)"}
    st = status(scene)
    if st["ready"]:
        return {"pass_gate": "passed"}
    if skip_reason and skip_reason.strip():
        return {
            "pass_gate": "overridden",
            "skipped": st["missing"],
            "reason": skip_reason.strip(),
            "tell_the_user": "This export skipped part of the required Cascadeur pass. "
            "Say which steps and why when you report it.",
        }
    lines = "; ".join(f"{k}: {v}" for k, v in st["missing"].items())
    raise RuntimeError(
        f"Export refused for {scene!r}: the full Cascadeur pass is not current ({lines}). "
        "A take is done only after contacts, AutoPhysics with collision cleaning, and "
        "take_audit, all after the last edit. If a step truly does not apply, pass "
        "skip_pass_reason and tell the user what was skipped."
    )
