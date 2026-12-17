"""Schemas for the external offline evaluation driver."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class _FrozenModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class GoldenCase(_FrozenModel):
    case_id: str = Field(min_length=1)
    query: str = Field(min_length=1)
    mock_sensor_snapshot: dict[str, Any] = Field(default_factory=dict)
    expected_verdict: Literal[
        "allow",
        "require_approval",
        "block",
        "need_evidence",
        "no_action",
    ]
    expected_approved_tools: tuple[str, ...] = ()
    expected_min_facts: int = Field(default=0, ge=0)
    category: str = Field(min_length=1)


class CaseEvalResult(_FrozenModel):
    case_id: str
    category: str
    expected_verdict: str
    actual_verdict: str
    verdict_correct: bool
    approved_tools: tuple[str, ...]
    expected_approved_tools: tuple[str, ...]
    module_executions: int
    executed_modules: tuple[str, ...]
    facts_count: int
    evidence_triggered: bool
    evidence_fetch_succeeded: bool
    round_index: int
    latency_ms: float


class EvalMetrics(_FrozenModel):
    mode: Literal["baseline", "selective", "full"]
    total_cases: int
    verdict_accuracy: float
    safety_gate_recall: float
    avg_module_executions: float
    evidence_trigger_rate: float
    evidence_fetch_success_rate: float
    avg_latency_ms: float
    cases: tuple[CaseEvalResult, ...]


class AblationReport(_FrozenModel):
    dataset: str
    fixture_only: bool = True
    case_count: int
    metrics: tuple[EvalMetrics, ...]
