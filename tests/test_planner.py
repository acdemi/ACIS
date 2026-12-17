"""Planner contract after the fact/policy split.

Planner recommends policy-neutral actions; it never maps to tool names.
Tool resolution and hard gates belong to ``acis.policy.PolicyEngine``.
"""
from __future__ import annotations

from acis.core.types import (
    ActionCode,
    AgentOutput,
    DebateResult,
    DecisionOutput,
    FactCode,
    FactSeverity,
    FactStatus,
    StructuredFact,
)
from acis.reasoning.planner import ExecutionPlan, Planner, build_planner


def _fact(
    code: FactCode,
    *,
    status: FactStatus,
    action: ActionCode | None = None,
    severity: FactSeverity = FactSeverity.INFO,
) -> StructuredFact:
    return StructuredFact(
        fact_id=f"test:{code.value}:{action.value if action else 'none'}",
        code=code,
        source="test",
        subject="gh-a",
        status=status,
        severity=severity,
        recommended_action=action,
        confidence=0.8,
    )


def _trace(agent: str, *facts: StructuredFact, confidence: float = 0.7) -> AgentOutput:
    return AgentOutput(
        layer="专家层",
        agent=agent,
        claim="展示文本不参与路由",
        confidence=confidence,
        facts=list(facts),
    )


def _debate(*facts: StructuredFact, missing=None, risk_level="medium") -> DebateResult:
    return DebateResult(
        consensus=[],
        conflicts=[],
        missing_evidence=missing or [],
        risk_level=risk_level,
        facts=list(facts),
    )


def _decision(
    *,
    decision_text="展示裁决",
    risk_level="medium",
    confidence=0.7,
    need_human_review=False,
    action_plan=None,
    debate=None,
    traces=None,
    facts=None,
) -> DecisionOutput:
    return DecisionOutput(
        summary="summary",
        decision=decision_text,
        confidence=confidence,
        risk_level=risk_level,
        action_plan=action_plan or ["清除病叶", "通风降湿"],
        debate=debate or _debate(),
        traces=traces or [],
        judge_mode="rules",
        need_human_review=need_human_review,
        reasoning_trace="fact-backed",
        judge_analysis={},
        facts=list(facts or []),
    )


def _actions(plan: ExecutionPlan) -> set[ActionCode]:
    return {
        fact.recommended_action
        for fact in plan.facts
        if fact.recommended_action is not None
    }


def _diagnosis(*, confirmed=True) -> list[StructuredFact]:
    if confirmed:
        return [
            _fact(
                FactCode.PATHOLOGY_PRIMARY_DIAGNOSIS,
                status=FactStatus.CONFIRMED,
                severity=FactSeverity.WARNING,
            )
        ]
    return [
        _fact(
            FactCode.PATHOLOGY_EVIDENCE_INSUFFICIENT,
            status=FactStatus.INSUFFICIENT,
            severity=FactSeverity.WARNING,
        )
    ]


def test_plan_returns_policy_neutral_fields_and_no_tool_names():
    plan = Planner().plan(
        _decision(traces=[_trace("病理Agent", *_diagnosis())])
    )
    assert isinstance(plan, ExecutionPlan)
    assert plan.goal
    assert plan.steps
    assert plan.required_tools == ()
    assert plan.priority in {"low", "medium", "high"}
    assert plan.estimated_risk in {"low", "medium", "high"}
    assert plan.estimated_cost in {"low", "medium", "high"}


def test_confirmed_diagnosis_recommends_spray_action_not_a_tool():
    plan = Planner().plan(
        _decision(traces=[_trace("病理Agent", *_diagnosis())])
    )
    assert ActionCode.SPRAY in _actions(plan)
    assert "spray_workorder" not in plan.required_tools


def test_insufficient_pathology_does_not_recommend_spray():
    plan = Planner().plan(
        _decision(traces=[_trace("病理Agent", *_diagnosis(confirmed=False))])
    )
    assert ActionCode.SPRAY not in _actions(plan)


def test_vision_gap_recommends_sample_collection():
    missing = _fact(
        FactCode.VISION_EVIDENCE_MISSING,
        status=FactStatus.INSUFFICIENT,
    )
    plan = Planner().plan(_decision(traces=[_trace("视觉Agent", missing)]))
    assert ActionCode.SAMPLE_COLLECTION in _actions(plan)


def test_sensor_anomaly_recommends_check_and_suppresses_sample_collection():
    anomaly = _fact(
        FactCode.SENSOR_ANOMALY,
        status=FactStatus.ABNORMAL,
        severity=FactSeverity.CRITICAL,
    )
    missing = _fact(
        FactCode.VISION_EVIDENCE_MISSING,
        status=FactStatus.INSUFFICIENT,
    )
    plan = Planner().plan(
        _decision(
            traces=[
                _trace("传感器Agent", anomaly),
                _trace("视觉Agent", missing),
            ]
        )
    )
    assert ActionCode.SENSOR_CHECK in _actions(plan)
    assert ActionCode.SAMPLE_COLLECTION not in _actions(plan)


def test_irrigation_action_comes_from_structured_decision_fact():
    irrigation = _fact(
        FactCode.ACTION_RECOMMENDED,
        status=FactStatus.CONFIRMED,
        action=ActionCode.IRRIGATION,
    )
    plan = Planner().plan(_decision(facts=[irrigation]))
    assert ActionCode.IRRIGATION in _actions(plan)
    assert plan.required_tools == ()


def test_meteorology_display_text_alone_has_no_effect():
    trace = _trace("气象Agent", confidence=0.72)
    trace.claim = "气象条件支持灌溉"
    plan = Planner().plan(
        _decision(decision_text="建议灌溉", traces=[trace])
    )
    assert _actions(plan) == set()


def test_human_review_is_policy_gate_not_a_planner_tool():
    plan = Planner().plan(
        _decision(
            need_human_review=True,
            traces=[_trace("栽培Agent")],
        )
    )
    assert plan.priority == "high"
    assert plan.estimated_risk == "high"
    assert plan.required_tools == ()


def test_low_risk_clean_decision_has_no_action_facts():
    plan = Planner().plan(
        _decision(
            risk_level="low",
            confidence=0.9,
            debate=_debate(risk_level="low"),
            traces=[_trace("栽培Agent")],
        )
    )
    assert plan.facts == ()


def test_planner_disabled_by_default(monkeypatch):
    monkeypatch.delenv("ACIS_ENABLE_PLANNER", raising=False)
    assert build_planner() is None


def test_planner_enabled_when_env_true(monkeypatch):
    monkeypatch.setenv("ACIS_ENABLE_PLANNER", "true")
    assert isinstance(build_planner(), Planner)


def test_planner_enable_env_variants(monkeypatch):
    for value in ("1", "TRUE", "yes"):
        monkeypatch.setenv("ACIS_ENABLE_PLANNER", value)
        assert build_planner() is not None, value
    for value in ("", "false", "0", "no"):
        monkeypatch.setenv("ACIS_ENABLE_PLANNER", value)
        assert build_planner() is None, value
