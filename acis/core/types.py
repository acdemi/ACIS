"""Agent base types shared across all agent modules.

Refactored from orchestrator.py to avoid circular imports.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal


class FactStatus(StrEnum):
    """Lifecycle/result state of one machine-readable fact."""

    CONFIRMED = "confirmed"
    SUSPECTED = "suspected"
    ABNORMAL = "abnormal"
    INSUFFICIENT = "insufficient"
    NORMAL = "normal"
    CONFLICT = "conflict"


class FactSeverity(StrEnum):
    """Severity is also used for risk aggregation; display text is not."""

    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class ActionCode(StrEnum):
    """Stable action identifiers. Tools are resolved from these by policy."""

    IRRIGATION = "irrigation"
    DRAINAGE = "drainage"
    SPRAY = "spray"
    VENTILATION = "ventilation"
    SENSOR_CHECK = "sensor_check"
    SAMPLE_COLLECTION = "sample_collection"
    HUMAN_REVIEW = "human_review"
    NONE = "none"


class FactCode(StrEnum):
    """The closed machine vocabulary used for routing and conflict detection."""

    SENSOR_ANOMALY = "sensor.anomaly"
    SENSOR_DATA_STALE = "sensor.data_stale"
    ENV_HUMIDITY_HIGH = "env.humidity_high"
    ENV_HUMIDITY_LOW = "env.humidity_low"
    ENV_TEMP_HIGH = "env.temp_high"
    ENV_TEMP_LOW = "env.temp_low"
    SOIL_MOISTURE_LOW = "soil.moisture_low"
    SOIL_MOISTURE_HIGH = "soil.moisture_high"
    WEATHER_RAIN_EXPECTED = "weather.rain_expected"
    VISION_SYMPTOM_DETECTED = "vision.symptom_detected"
    VISION_EVIDENCE_MISSING = "vision.evidence_missing"

    PATHOLOGY_PRIMARY_DIAGNOSIS = "pathology.primary_diagnosis"
    PATHOLOGY_EVIDENCE_INSUFFICIENT = "pathology.evidence_insufficient"
    PATHOLOGY_ALTERNATIVE_CANDIDATE = "pathology.alternative_candidate"
    CULTIVATION_WATER_DEFICIT = "cultivation.water_deficit"
    CULTIVATION_WATER_EXCESS = "cultivation.water_excess"
    ECONOMY_COST_HIGH = "economy.cost_high"
    ECOLOGY_SPRAY_RESTRICTED = "ecology.spray_restricted"
    KG_CONSTRAINT_TRIGGERED = "kg.constraint_triggered"

    CULTIVATION_HIGH_HUMIDITY = "cultivation.high_humidity"
    CULTIVATION_HIGH_TEMPERATURE = "cultivation.high_temperature"
    MEMORY_DIAGNOSIS_SUPPORT = "memory.diagnosis_support"
    MEMORY_CASE_CONFIRMED = "memory.case_confirmed"

    DEBATE_CONFLICT_DETECTED = "debate.conflict_detected"
    DEBATE_CONFLICT_RESOLVED = "debate.conflict_resolved"
    DEBATE_EVIDENCE_GAP = "debate.evidence_gap"
    ACTION_RECOMMENDED = "decision.action_recommended"
    HUMAN_REVIEW_REQUIRED = "decision.human_review_required"


@dataclass(frozen=True)
class StructuredFact:
    """Immutable machine fact; display prose is deliberately kept separate."""

    fact_id: str
    code: FactCode
    source: str
    status: FactStatus
    subject: str | None = None
    severity: FactSeverity = FactSeverity.INFO
    metric: str | None = None
    value: float | int | str | bool | None = None
    unit: str | None = None
    threshold_result: Literal["above", "below", "within", "unknown"] | None = None
    recommended_action: ActionCode | None = None
    confidence: float = 1.0
    evidence_refs: tuple[str, ...] = ()
    display_meta: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not 0.0 <= float(self.confidence) <= 1.0:
            raise ValueError("fact confidence must be within [0, 1]")
        if self.threshold_result not in {None, "above", "below", "within", "unknown"}:
            raise ValueError("unsupported threshold_result")


@dataclass
class AgentOutput:
    layer: str
    agent: str
    claim: str
    confidence: float
    evidence: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    recommendations: list[str] = field(default_factory=list)
    # ACIS 2.0: counterfactual reasoning - alternative diagnosis an expert
    # considered but rejected. Format: {alternative, rejection_reason}.
    counterfactual: dict[str, Any] = field(default_factory=dict)

    # ACIS cognitive upgrade: hypothetical observations that would change
    # this expert conclusion. Optional list[str], defaults to empty list.
    # Each entry is a free-form statement, e.g. if leaf lesions had concentric
    # rings, Alternaria would become the preferred diagnosis. Intended for
    # later Judge robustness analysis.
    counterfactual_observations: list[str] = field(default_factory=list)
    execution: dict[str, Any] = field(default_factory=dict)
    facts: list[StructuredFact] = field(default_factory=list)


@dataclass
class RequestContext:
    query: str
    greenhouse_id: str | None
    crop: str
    image_path: str | None = None
    intent: str = "diagnose"
    intents: tuple[str, ...] = ()
    resolution_status: str = "resolved"
    resolution_conflict_reason: str | None = None

    def __post_init__(self) -> None:
        if not self.intents:
            self.intents = (self.intent,)


@dataclass
class DebateResult:
    consensus: list[str]
    conflicts: list[str]
    missing_evidence: list[str]
    risk_level: str
    critic: dict[str, Any] = field(default_factory=dict)
    facts: list[StructuredFact] = field(default_factory=list)


@dataclass
class DecisionOutput:
    summary: str
    decision: str
    confidence: float
    risk_level: str
    action_plan: list[str]
    debate: DebateResult
    traces: list[AgentOutput]
    judge_mode: str = "rules"
    need_human_review: bool = False
    reasoning_trace: str = ""
    judge_analysis: dict[str, Any] = field(default_factory=dict)
    decision_id: int | None = None
    #: Optional additive observability — token usage from the LLM judge call.
    #: Present only when the DeepSeek response exposes ``usage``; None otherwise.
    token_usage: dict[str, int] | None = None
    facts: list[StructuredFact] = field(default_factory=list)
