"""Public contracts for the deterministic action policy module."""
from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from acis.core.types import ActionCode, FactCode


class PolicyVerdict(StrEnum):
    ALLOW = "allow"
    REQUIRE_APPROVAL = "require_approval"
    BLOCK = "block"
    NEED_EVIDENCE = "need_evidence"
    NO_ACTION = "no_action"


class ContextResolutionStatus(StrEnum):
    RESOLVED = "resolved"
    AMBIGUOUS = "ambiguous"
    UNKNOWN = "unknown"


class _FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True)


class ResolvedContext(_FrozenModel):
    greenhouse_id: str | None = None
    resolution_status: ContextResolutionStatus
    conflict_reason: str | None = None
    crop_id: str | None = None
    growth_stage: str | None = None
    intents: tuple[str, ...] = ()


class ToolSpec(_FrozenModel):
    action_code: ActionCode
    tool_name: str
    risk_tier: Literal["read_only", "actuation"]
    required_facts: tuple[FactCode, ...] = ()
    freshness_sensitive_facts: tuple[FactCode, ...] = ()
    default_requires_approval: bool = False
    min_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    parameters: dict[str, Any] = Field(default_factory=dict)
    timeout_seconds: float = 30.0
    retry_max_attempts: int = 1
    retry_backoff_seconds: float = 0.0


class ActionPolicyRule(_FrozenModel):
    policy_id: str
    version: str
    target_action: ActionCode
    effect: Literal["allow", "require_approval", "block"]
    when_all_facts: tuple[FactCode, ...] = ()
    when_any_facts: tuple[FactCode, ...] = ()
    forbidden_crops: tuple[str, ...] = ()
    forbidden_stages: tuple[str, ...] = ()
    reason: str


class ToolRequest(_FrozenModel):
    request_id: str
    tool_name: str
    action_code: ActionCode
    parameters: dict[str, Any] = Field(default_factory=dict)
    priority: Literal["low", "medium", "high"] = "medium"
    timeout: float = 30.0
    retry_max_attempts: int = Field(default=1, ge=1)
    retry_backoff_seconds: float = Field(default=0.0, ge=0.0)


class EvidenceRequest(_FrozenModel):
    request_id: str
    kind: Literal["context", "fact", "freshness"]
    reason: str
    fact_code: FactCode | None = None
    subject: str | None = None


class HumanReviewTicket(_FrozenModel):
    ticket_id: str
    decision_id: str
    reasons: tuple[str, ...]


class PolicyTraceItem(_FrozenModel):
    gate: str
    verdict: PolicyVerdict | None
    reason: str
    matched_rules: tuple[str, ...] = ()


class PolicyDecision(_FrozenModel):
    decision_id: str
    verdict: PolicyVerdict
    approved_requests: tuple[ToolRequest, ...] = ()
    pending_proposals: tuple[ToolRequest, ...] = ()
    evidence_requests: tuple[EvidenceRequest, ...] = ()
    review_ticket: HumanReviewTicket | None = None
    audit_trail: tuple[PolicyTraceItem, ...] = ()


class PolicyViolationError(RuntimeError):
    """Raised when execution is attempted without an ALLOW policy decision."""


__all__ = [
    "ActionPolicyRule",
    "ContextResolutionStatus",
    "EvidenceRequest",
    "HumanReviewTicket",
    "PolicyDecision",
    "PolicyTraceItem",
    "PolicyVerdict",
    "PolicyViolationError",
    "ResolvedContext",
    "ToolRequest",
    "ToolSpec",
]
