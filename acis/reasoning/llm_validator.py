"""Constrained outputs and deterministic validation for optional LLM seams."""
from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from acis.core.types import (
    ActionCode,
    FactCode,
    FactSeverity,
    FactStatus,
    StructuredFact,
)


class CandidateSelectionStatus(StrEnum):
    SELECTED = "selected"
    INSUFFICIENT = "insufficient"
    UNKNOWN = "unknown"


class _StrictOutput(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ConstrainedCriticOutput(_StrictOutput):
    status: CandidateSelectionStatus
    resolved_conflict_ids: tuple[str, ...] = ()
    winning_fact_ids: tuple[str, ...] = ()
    requires_human_review: bool = False
    rationale: str = ""


class ConstrainedJudgeOutput(_StrictOutput):
    status: CandidateSelectionStatus
    selected_hypothesis_id: str | None = None
    recommended_actions: tuple[ActionCode, ...] = ()
    risk_level: Literal["low", "medium", "high", "unknown"] = "unknown"
    supporting_fact_ids: tuple[str, ...] = ()
    explanation: str = ""


@dataclass(frozen=True)
class ValidationResult:
    valid: bool
    value: ConstrainedCriticOutput | ConstrainedJudgeOutput | None
    errors: tuple[str, ...] = ()


def _decode(
    raw: str | Mapping[str, Any] | BaseModel,
    model_type: type[BaseModel],
) -> tuple[BaseModel | None, tuple[str, ...]]:
    try:
        if isinstance(raw, str):
            payload = json.loads(raw)
        elif isinstance(raw, BaseModel):
            payload = raw.model_dump(mode="python")
        elif isinstance(raw, Mapping):
            payload = dict(raw)
        else:
            return None, (f"output must be JSON, mapping or model; got {type(raw).__name__}",)
    except json.JSONDecodeError as exc:
        return None, (f"invalid JSON: {exc.msg}",)
    if not isinstance(payload, Mapping):
        return None, ("output JSON must be an object",)
    try:
        return model_type.model_validate(payload), ()
    except ValidationError as exc:
        errors = tuple(
            f"{'.'.join(str(part) for part in error['loc']) or 'output'}: {error['msg']}"
            for error in exc.errors()
        )
        return None, errors


def validate_critic_output(
    raw: str | Mapping[str, Any] | ConstrainedCriticOutput,
    *,
    allowed_conflict_ids: set[str] | frozenset[str],
    allowed_fact_ids: set[str] | frozenset[str],
) -> ValidationResult:
    decoded, errors = _decode(raw, ConstrainedCriticOutput)
    if decoded is None:
        return ValidationResult(False, None, errors)
    assert isinstance(decoded, ConstrainedCriticOutput)
    issues = list(errors)

    unknown_conflicts = set(decoded.resolved_conflict_ids) - set(allowed_conflict_ids)
    if unknown_conflicts:
        issues.append(
            "resolved_conflict_ids outside whitelist: "
            + ", ".join(sorted(unknown_conflicts))
        )
    unknown_facts = set(decoded.winning_fact_ids) - set(allowed_fact_ids)
    if unknown_facts:
        issues.append(
            "winning_fact_ids outside whitelist: " + ", ".join(sorted(unknown_facts))
        )

    if decoded.status == CandidateSelectionStatus.SELECTED:
        if not decoded.resolved_conflict_ids:
            issues.append("selected critic output must resolve at least one conflict")
        if not decoded.winning_fact_ids:
            issues.append("selected critic output must cite at least one winning fact")
    else:
        if decoded.resolved_conflict_ids:
            issues.append("non-selected critic output cannot resolve conflicts")
        if decoded.winning_fact_ids:
            issues.append("non-selected critic output cannot select winning facts")

    if issues:
        return ValidationResult(False, None, tuple(issues))
    return ValidationResult(True, decoded)


def validate_judge_output(
    raw: str | Mapping[str, Any] | ConstrainedJudgeOutput,
    *,
    allowed_hypothesis_ids: set[str] | frozenset[str],
    allowed_actions: set[ActionCode] | frozenset[ActionCode],
    allowed_fact_ids: set[str] | frozenset[str],
) -> ValidationResult:
    decoded, errors = _decode(raw, ConstrainedJudgeOutput)
    if decoded is None:
        return ValidationResult(False, None, errors)
    assert isinstance(decoded, ConstrainedJudgeOutput)
    issues = list(errors)

    selected_id = decoded.selected_hypothesis_id
    if selected_id is not None and selected_id not in allowed_hypothesis_ids:
        issues.append(f"selected_hypothesis_id outside whitelist: {selected_id}")
    illegal_actions = set(decoded.recommended_actions) - set(allowed_actions)
    if illegal_actions:
        issues.append(
            "recommended_actions outside whitelist: "
            + ", ".join(sorted(action.value for action in illegal_actions))
        )
    unknown_facts = set(decoded.supporting_fact_ids) - set(allowed_fact_ids)
    if unknown_facts:
        issues.append(
            "supporting_fact_ids outside whitelist: "
            + ", ".join(sorted(unknown_facts))
        )

    if decoded.status == CandidateSelectionStatus.SELECTED:
        if not selected_id:
            issues.append("selected judge output requires selected_hypothesis_id")
        if not decoded.supporting_fact_ids:
            issues.append("selected judge output requires supporting_fact_ids")
    else:
        if selected_id is not None:
            issues.append("non-selected judge output cannot select a hypothesis")
        if decoded.recommended_actions:
            issues.append("non-selected judge output cannot recommend actions")

    if issues:
        return ValidationResult(False, None, tuple(issues))
    return ValidationResult(True, decoded)


def human_review_fact_for_validation_error(
    *,
    subject: str | None,
    errors: tuple[str, ...],
    source: str = "llm_validator",
) -> StructuredFact:
    """Create the sole fact allowed after an invalid model response."""

    return StructuredFact(
        fact_id=f"{source}:{subject or 'unknown'}:{FactCode.HUMAN_REVIEW_REQUIRED.value}",
        code=FactCode.HUMAN_REVIEW_REQUIRED,
        source=source,
        subject=subject,
        status=FactStatus.CONFIRMED,
        severity=FactSeverity.WARNING,
        value="llm_output_rejected",
        confidence=1.0,
        display_meta={"validation_errors": list(errors)},
    )


class LLMOutputRejected(ValueError):
    """Raised by an LLM seam after deterministic validation rejects a response."""

    def __init__(self, errors: tuple[str, ...]):
        self.errors = errors
        super().__init__("; ".join(errors))


__all__ = [
    "CandidateSelectionStatus",
    "ConstrainedCriticOutput",
    "ConstrainedJudgeOutput",
    "LLMOutputRejected",
    "ValidationResult",
    "human_review_fact_for_validation_error",
    "validate_critic_output",
    "validate_judge_output",
]
