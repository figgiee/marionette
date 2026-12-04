"""Typed results for the tools whose replies an agent or the bench reads field by field.

A tool that returns one of these models gets an ``outputSchema`` in ``tools/list`` and
sends ``structuredContent`` with its reply, so a client can check the shape instead of
guessing it from prose. Fields that every reply carries are required; the rest are
optional and left out of the reply when the tool did not set them. A model accepts keys it
does not declare, so a new detail in a reply never fails a call that already ran.

Python callers keep reading results by key (``result["passed"]``, ``result.get("floor")``,
``"warning" in result``). A result is not a dict: ``model_dump()`` gives one, for
``json.dumps`` or a report file.
"""

from __future__ import annotations

import json
from typing import Any, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_serializer

Number = int | float
Span = list[int]


class ToolResult(BaseModel):
    """Base for typed tool results: extra keys allowed, unset fields left out, read by key."""

    model_config = ConfigDict(extra="allow")

    @model_serializer(mode="wrap")
    def _only_what_was_set(self, handler: Any) -> dict[str, Any]:
        data = handler(self)
        keep = self.model_fields_set | set(self.model_extra or ())
        return {k: v for k, v in data.items() if k in keep}

    def __getitem__(self, key: str) -> Any:
        extra = self.model_extra or {}
        if key in extra:  # first: an extra key may share a name with a method (``get``)
            return extra[key]
        if key in self.model_fields_set:
            return getattr(self, key)
        raise KeyError(key)

    def __contains__(self, key: object) -> bool:
        return key in self.model_fields_set or key in (self.model_extra or {})

    def get(self, key: str, default: Any = None) -> Any:
        return self[key] if key in self else default


T = TypeVar("T", bound=ToolResult)


class ResultShapeError(RuntimeError):
    """A tool ran, but its reply does not fit the result it declares."""


def typed(model: type[T], payload: dict[str, Any]) -> T:
    """Build ``model`` from a tool's reply.

    A client refuses structured content that does not fit the tool's ``outputSchema``, so a
    reply that does not fit cannot be sent as a result at all. The tool has already run
    by then (a physics pass has changed the scene), and an agent that only saw "failed"
    would run it again. The error therefore says the tool finished and carries the whole
    reply, so nothing is lost and nothing is repeated. The tests check every model against
    the replies its tool builds; this is for a shape nobody foresaw.
    """
    try:
        return model.model_validate(payload)
    except ValidationError as exc:
        fields = ", ".join(sorted({str(e["loc"][0]) for e in exc.errors() if e["loc"]}))
        raise ResultShapeError(
            "The tool finished, and anything it changes in the scene is already changed: do "
            "not run it again because of this error. Its reply does not fit "
            f"{model.__name__} (fields: {fields}), which is a fault in marionette-mcp to "
            "report. The reply was:\n" + json.dumps(payload, indent=1, default=str)
        ) from exc


class PassStatus(ToolResult):
    """Which steps of the full Cascadeur pass are current for a scene."""

    scene: str | None = Field(description="The scene's file path, or its tab name when unsaved.")
    missing: dict[str, str] = Field(
        description="Steps still owed (contacts, physics, audit), each with the reason."
    )
    ready: bool = Field(description="True when nothing is missing: the export tools will run.")
    steps: dict[str, Any] = Field(
        description="What the ledger recorded per step: when it ran and its detail."
    )


class AuditProblem(ToolResult):
    kind: str = Field(
        description="floor, foot_slide, held_jump, last_frame, no_checks or partial_range."
    )
    why: str = Field(description="What is wrong and what to do about it.")
    object: str | None = Field(default=None, description="The joint or point at fault.")
    frames: list[list[Number]] | None = Field(
        default=None, description="For floor: runs of [first frame, last frame, deepest cm]."
    )
    spans: list[dict[str, Any]] | None = Field(
        default=None, description="For foot_slide: planted spans and how far the foot skated."
    )
    sections: list[dict[str, Any]] | None = Field(
        default=None, description="For held_jump: up to 20 STEP sections (layer, from, to)."
    )
    count: int | None = Field(default=None, description="For held_jump: how many sections.")


class TakeAuditResult(ToolResult):
    scene: str | None = Field(description="The audited scene's ledger key.")
    frames: Span = Field(description="[first, last] frame audited.")
    passed: bool = Field(description="True when no problem was found over the whole clip.")
    problems: list[AuditProblem] = Field(description="Every fault found; empty when passed.")
    floor: dict[str, list[list[Number]]] = Field(
        description="Per joint (and 'blade'): runs of [first frame, last frame, deepest cm] "
        "below the floor."
    )
    foot_slides: dict[str, list[dict[str, Any]]] = Field(
        description="Per foot: planted spans where it skates more than the tolerance."
    )
    held_jumps: int = Field(description="STEP sections longer than a frame.")
    last_frame_keyed: bool = Field(description="False means the clip loops to its first pose.")
    pass_status: PassStatus = Field(description="The pass ledger after this audit.")
    note: str


class LintTakeResult(ToolResult):
    gravity_per_frame_cm: float = Field(description="Gravity in cm per frame squared.")
    clip_frames: int | None = Field(description="Frames in the clip.")
    problems: list[dict[str, Any]] = Field(
        description="Faults, each with kind and why: planted_point_slides or airborne_phase."
    )
    airborne_phases: list[dict[str, Any]] = Field(
        description="Every span with no support, with its rise against a ballistic arc."
    )
    passed: bool = Field(description="True when no fault was found.")
    contacts_read_from_scene: dict[str, list[Span]] | None = Field(
        default=None, description="The spans read from the scene when contacts was not passed."
    )
    in_place_detected: bool | None = Field(
        default=None, description="Set when in_place was left out: what the take looks like."
    )


class PhysicsStep(ToolResult):
    step: str = Field(description="The step name as given in steps.")
    action: str = Field(description="The Cascadeur action that was called.")
    ran: bool | None = Field(
        default=None, description="Whether Cascadeur's log confirms it; absent if unknowable."
    )
    error: str | None = Field(default=None, description="Set when Cascadeur refused the action.")
    solver_finished: bool | None = Field(
        default=None, description="AutoPhysics logged 'Autophysics core finished'."
    )
    recovered: str | None = Field(
        default=None, description="Set when Snap found AutoPhysics off and the step retried."
    )


class PhysicsPassResult(ToolResult):
    steps: list[PhysicsStep] = Field(description="One entry per step, in the order run.")
    max_change_cm: dict[str, float] = Field(
        description="Per sampled object: the furthest physics moved it."
    )
    changed: bool = Field(description="True when any sampled object moved more than 0.01 cm.")
    keys_after: int = Field(description="Key frames in the take after the pass.")
    open_dialogs: list[Any] = Field(description="Cascadeur dialogs still open after the pass.")
    steps_not_run: list[str] = Field(description="Steps the log does not confirm.")
    counts_as_physics_pass: bool = Field(
        description="True only for autophysics_on, autophysics_snap and collision_cleaning, "
        "in order, over the whole clip, each confirmed, with no dialog left open."
    )
    warning: str | None = None
    pass_note: str | None = Field(default=None, description="Why this was not a full pass.")
    contacts_stale: str | None = Field(
        default=None, description="Set when contacts are older than the last edit."
    )


class DigestTakeResult(ToolResult):
    kind: str
    frames: Span = Field(description="[first, last] frame digested.")
    fps: float
    step: int
    duration_s: float
    supports: list[dict[str, Any]] = Field(
        description="Runs of frames with the same support (which limbs are planted, or airborne)."
    )
    contacts: dict[str, list[Span]] = Field(description="Per limb: the spans it is planted.")
    airborne: list[Span] = Field(description="Spans with no support.")
    key_pose_candidates: list[Any] = Field(description="Frames where the body slows.")
    fastest_frames: list[Any]
    body_speed_cm_s: str = Field(description="Where the per-frame curve is (digest_json).")
    chart: str = Field(description="The whole take in a few lines of text.")
    digest_json: str = Field(description="File with the full digest, for compare_digests.")
    com_height_cm: str | None = None
    in_place: dict[str, Any] | None = Field(
        default=None, description="Set for a walk or run on the spot: the belt speed read."
    )
    root_travel_cm: dict[str, float] | None = None


class CompareDigestsResult(ToolResult):
    checks: dict[str, bool] = Field(description="Each threshold check by name.")
    passed: bool = Field(description="True when there is at least one check and all pass.")
    duration_ratio: float | None = None
    phase_shift_frac: float | None = None
    motion_curve_correlation: float | None = None
    support_agreement: float | None = None
    key_pose_offsets_frames: list[float] | None = None
    key_pose_max_offset_frames: float | None = None
    com_height_correlation: float | None = None
    com_range_ratio: float | None = None


class RigAuditResult(ToolResult):
    passed: bool = Field(
        description="False when reference joints are missing or a contact point lacks its "
        "FulcrumPoint behaviour."
    )
    object_count: int | None = None
    types: dict[str, int] | None = Field(default=None, description="Object count per type.")
    joint_count: int | None = None
    missing_joints: list[str]
    extra_joint_count: int | None = Field(
        default=None, description="Joints beyond the reference (twist, corrective, facial)."
    )
    contact_points_without_fulcrum: list[str]
    contact_point_behaviours: dict[str, dict[str, bool] | None] | None = None
    extra_joints: list[str] | None = Field(default=None, description="Only with detail=True.")
    names_by_type: dict[str, list[str]] | None = Field(
        default=None, description="Only with detail=True: object names per type."
    )
