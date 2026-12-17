from __future__ import annotations

from pathlib import Path

from acis.core.facts import FactView
from acis.core.types import (
    ActionCode,
    AgentOutput,
    DebateResult,
    DecisionOutput,
    FactCode,
    FactSeverity,
    FactStatus,
    RequestContext,
    StructuredFact,
)
from acis.policy import PolicyEngine, ResolvedContext
from acis.reasoning.debate.critic import CriticEngine
from acis.reasoning.debate.engine import DebateEngine
from acis.reasoning.planner import Planner


def _fact(
    code: FactCode,
    *,
    status: FactStatus,
    severity: FactSeverity = FactSeverity.INFO,
    action: ActionCode | None = None,
    value: object = None,
    source: str = "test",
) -> StructuredFact:
    return StructuredFact(
        fact_id=f"f:{code.value}:{action.value if action else 'none'}",
        code=code,
        source=source,
        subject="gh-a",
        status=status,
        severity=severity,
        value=value,
        recommended_action=action,
    )


def _outputs(display_text: str) -> list[AgentOutput]:
    return [
        AgentOutput(
            layer="专家层",
            agent="病理Agent",
            claim=display_text,
            warnings=[display_text],
            confidence=0.85,
            facts=[
                _fact(
                    FactCode.PATHOLOGY_PRIMARY_DIAGNOSIS,
                    status=FactStatus.CONFIRMED,
                    severity=FactSeverity.WARNING,
                    value="叶霉病",
                )
            ],
        ),
        AgentOutput(
            layer="专家层",
            agent="气象Agent",
            claim=display_text,
            warnings=[display_text],
            confidence=0.72,
            facts=[
                _fact(
                    FactCode.ACTION_RECOMMENDED,
                    status=FactStatus.SUSPECTED,
                    action=ActionCode.IRRIGATION,
                    source="meteorology_agent",
                )
            ],
        ),
        AgentOutput(
            layer="感知层",
            agent="传感器Agent",
            claim=display_text,
            warnings=[display_text],
            confidence=0.75,
            facts=[
                _fact(
                    FactCode.ENV_HUMIDITY_HIGH,
                    status=FactStatus.ABNORMAL,
                    severity=FactSeverity.WARNING,
                    value=90.0,
                )
            ],
        ),
    ]


def _decision(decision_text: str, outputs: list[AgentOutput]) -> DecisionOutput:
    return DecisionOutput(
        summary=decision_text,
        decision=decision_text,
        confidence=0.7,
        risk_level="high",
        action_plan=[decision_text],
        debate=DebateResult(
            consensus=[],
            conflicts=[],
            missing_evidence=[],
            risk_level="medium",
        ),
        traces=outputs,
        facts=[
            _fact(
                FactCode.ACTION_RECOMMENDED,
                status=FactStatus.CONFIRMED,
                action=ActionCode.SPRAY,
            ),
            _fact(
                FactCode.ACTION_RECOMMENDED,
                status=FactStatus.CONFIRMED,
                action=ActionCode.IRRIGATION,
            ),
        ],
    )


def test_fact_view_is_the_only_query_surface_used_for_control():
    facts = [
        _fact(
            FactCode.SENSOR_ANOMALY,
            status=FactStatus.ABNORMAL,
            severity=FactSeverity.CRITICAL,
        ),
        _fact(
            FactCode.ACTION_RECOMMENDED,
            status=FactStatus.CONFIRMED,
            action=ActionCode.SENSOR_CHECK,
        ),
    ]
    view = FactView(facts)

    assert view.has(FactCode.SENSOR_ANOMALY, status=FactStatus.ABNORMAL)
    assert view.recommended_actions() == {ActionCode.SENSOR_CHECK}
    assert view.source_fact_ids(FactCode.ACTION_RECOMMENDED) == (
        "f:decision.action_recommended:sensor_check",
    )


def test_redacted_display_text_does_not_change_debate_or_policy_routes():
    context = RequestContext(
        query="温室A黄瓜叶片黄斑",
        greenhouse_id="gh-a",
        crop="cucumber",
        intent="diagnose",
    )
    normal_outputs = _outputs("诊断和灌溉建议")
    redacted_outputs = _outputs("REDACTED_DISPLAY_TEXT")

    normal_debate = DebateEngine().run(normal_outputs, context)
    redacted_debate = DebateEngine().run(redacted_outputs, context)
    assert normal_debate.conflicts == redacted_debate.conflicts
    assert normal_debate.consensus == redacted_debate.consensus
    assert normal_debate.risk_level == redacted_debate.risk_level
    assert [fact.value for fact in normal_debate.facts] == [
        fact.value for fact in redacted_debate.facts
    ]

    normal_refined, normal_resolved = CriticEngine(use_llm=False).run(
        context, normal_outputs, normal_debate
    )
    redacted_refined, redacted_resolved = CriticEngine(use_llm=False).run(
        context, redacted_outputs, redacted_debate
    )
    assert normal_resolved.critic["conflict_type"] == (
        redacted_resolved.critic["conflict_type"]
    )
    assert normal_resolved.critic["down_weighted"] == (
        redacted_resolved.critic["down_weighted"]
    )
    assert [output.confidence for output in normal_refined] == [
        output.confidence for output in redacted_refined
    ]


def test_redacted_display_text_does_not_change_action_facts_or_policy_verdict():
    normal_outputs = _outputs("中文展示文本")
    redacted_outputs = _outputs("REDACTED_DISPLAY_TEXT")
    normal_plan = Planner().plan(_decision("建议灌溉和防治", normal_outputs))
    redacted_plan = Planner().plan(
        _decision("REDACTED_DISPLAY_TEXT", redacted_outputs)
    )

    normal_actions = {
        fact.recommended_action
        for fact in normal_plan.facts
        if fact.recommended_action is not None
    }
    redacted_actions = {
        fact.recommended_action
        for fact in redacted_plan.facts
        if fact.recommended_action is not None
    }
    assert normal_actions == redacted_actions
    assert normal_plan.required_tools == redacted_plan.required_tools == ()

    policy_context = ResolvedContext(
        greenhouse_id="gh-a",
        resolution_status="resolved",
        crop_id="cucumber",
    )
    engine = PolicyEngine()
    normal_policy = engine.evaluate(
        decision_id="normal",
        context=policy_context,
        fact_view=FactView.combine(
            normal_outputs[0].facts,
            normal_outputs[1].facts,
            normal_outputs[2].facts,
            normal_plan.facts,
        ),
    )
    redacted_policy = engine.evaluate(
        decision_id="redacted",
        context=policy_context,
        fact_view=FactView.combine(
            redacted_outputs[0].facts,
            redacted_outputs[1].facts,
            redacted_outputs[2].facts,
            redacted_plan.facts,
        ),
    )
    assert normal_policy.verdict == redacted_policy.verdict
    assert [request.tool_name for request in normal_policy.pending_proposals] == [
        request.tool_name for request in redacted_policy.pending_proposals
    ]


def test_control_modules_do_not_reintroduce_display_keyword_matching():
    banned = (
        "病理判断首选：",
        "病理证据不足",
        "支持灌溉",
        "湿度偏高",
        "最匹配",
        "历史案例",
    )
    roots = (
        Path("acis/reasoning/debate"),
        Path("acis/reasoning/planner"),
    )
    offenders = []
    for root in roots:
        for path in root.glob("*.py"):
            source = path.read_text(encoding="utf-8")
            for token in banned:
                if token in source:
                    offenders.append(f"{path}: {token}")
    for path in Path("acis/policy").glob("*.py"):
        source = path.read_text(encoding="utf-8")
        for token in ("claim", "warnings"):
            if token in source:
                offenders.append(f"{path}: {token}")
    assert offenders == []
