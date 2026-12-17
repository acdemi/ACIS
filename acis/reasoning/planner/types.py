"""ExecutionPlan dataclass for the Planner MVP (Sprint 01).

Sprint 01 positions the Planner after the Judge (decision-level action planning
per ADR-003), a pragmatic MVP subset of RFC-008. The Planner emits policy-neutral
fact recommendations; tool resolution and admission belong to PolicyEngine.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from acis.core.types import StructuredFact


@dataclass
class ExecutionPlan:
    """High-level execution plan derived from a Judge DecisionOutput."""

    goal: str
    steps: list[str] = field(default_factory=list)
    required_tools: tuple[str, ...] = ()
    priority: str = "medium"
    estimated_risk: str = "medium"
    estimated_cost: str = "medium"
    #: Policy-neutral action recommendations. Tool names are resolved only by
    #: PolicyEngine; ``required_tools`` remains for legacy preview callers.
    facts: tuple[StructuredFact, ...] = ()
