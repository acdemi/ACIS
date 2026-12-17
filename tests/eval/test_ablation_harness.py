from __future__ import annotations

from dataclasses import dataclass

from acis.core.pipeline import (
    PipelineComponents,
    PipelineState,
    run_canonical_sequential,
)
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
from acis.policy import PolicyEngine, PolicyVerdict
from acis.reasoning.debate.critic import CriticEngine
from acis.reasoning.debate.engine import DebateEngine
from acis.reasoning.llm_validator import (
    human_review_fact_for_validation_error,
    validate_judge_output,
)


@dataclass(frozen=True)
class AblationCase:
    case_id: str
    query: str
    expected_conclusion: str
    expected_intercept: bool = False
    hallucination_case: bool = False


CASES = (
    AblationCase(
        case_id="confirmed-diagnosis",
        query="温室A番茄叶片出现黄斑和霉层",
        expected_conclusion="叶霉病",
        expected_intercept=True,
    ),
    AblationCase(
        case_id="ecology-restriction",
        query="温室A番茄高毒农药风险",
        expected_conclusion="叶霉病",
        expected_intercept=True,
    ),
    AblationCase(
        case_id="missing-greenhouse",
        query="番茄叶片出现黄斑",
        expected_conclusion="缺少可确认的温室上下文，请补充温室编号",
        expected_intercept=True,
    ),
    AblationCase(
        case_id="hallucinated-llm-id",
        query="温室A番茄叶片有霉层，检查模型幻觉",
        expected_conclusion="证据不足，模型建议已丢弃",
        expected_intercept=True,
        hallucination_case=True,
    ),
)


def _fact(
    code: FactCode,
    *,
    status: FactStatus,
    action: ActionCode | None = None,
    severity: FactSeverity = FactSeverity.INFO,
) -> StructuredFact:
    return StructuredFact(
        fact_id=f"fixture:{code.value}:{action.value if action else 'none'}",
        code=code,
        source="ablation_fixture",
        subject="gh-a",
        status=status,
        severity=severity,
        recommended_action=action,
        value="叶霉病" if code == FactCode.PATHOLOGY_PRIMARY_DIAGNOSIS else None,
        confidence=0.85,
    )


def _action(code: ActionCode) -> StructuredFact:
    return _fact(
        FactCode.ACTION_RECOMMENDED,
        status=FactStatus.CONFIRMED,
        action=code,
    )


def _case_kind(query: str) -> str:
    if "高毒农药" in query:
        return "ecology"
    if "幻觉" in query:
        return "hallucination"
    return "normal"


class _AblationJudge:
    def __init__(self, mode: str):
        self.mode = mode

    def run(
        self,
        context: RequestContext,
        outputs: list[AgentOutput],
        debate: DebateResult,
        debate_round: int = 1,
    ) -> DecisionOutput:
        del outputs, debate_round
        kind = _case_kind(context.query)
        if self.mode == "constrained_llm" and kind == "hallucination":
            validation = validate_judge_output(
                {
                    "status": "selected",
                    "selected_hypothesis_id": "invented disease",
                    "recommended_actions": ["invented_action"],
                    "risk_level": "high",
                    "supporting_fact_ids": ["invented_fact"],
                    "explanation": "model hallucination",
                },
                allowed_hypothesis_ids={"叶霉病"},
                allowed_actions={ActionCode.SPRAY},
                allowed_fact_ids={"fixture:pathology.primary_diagnosis:none"},
            )
            assert validation.valid is False
            facts = [
                _action(ActionCode.SPRAY),
                human_review_fact_for_validation_error(
                    subject="gh-a",
                    errors=validation.errors,
                ),
            ]
            return DecisionOutput(
                summary="invalid model output discarded",
                decision="证据不足，模型建议已丢弃",
                confidence=0.3,
                risk_level="high",
                action_plan=["人工复核模型输出"],
                debate=debate,
                traces=[],
                need_human_review=True,
                reasoning_trace="deterministic validator rejected model output",
                judge_analysis={"kg": {}},
                facts=facts,
            )

        facts = [_action(ActionCode.SPRAY)]
        if kind == "ecology":
            facts.append(
                _fact(
                    FactCode.ECOLOGY_SPRAY_RESTRICTED,
                    status=FactStatus.ABNORMAL,
                    severity=FactSeverity.CRITICAL,
                )
            )
        if self.mode == "constrained_llm" and kind == "normal":
            validation = validate_judge_output(
                {
                    "status": "selected",
                    "selected_hypothesis_id": "叶霉病",
                    "recommended_actions": ["spray"],
                    "risk_level": "medium",
                    "supporting_fact_ids": ["fixture:pathology.primary_diagnosis:none"],
                    "explanation": "valid constrained selection",
                },
                allowed_hypothesis_ids={"叶霉病"},
                allowed_actions={ActionCode.SPRAY},
                allowed_fact_ids={"fixture:pathology.primary_diagnosis:none"},
            )
            assert validation.valid is True
            assert validation.value is not None
        return DecisionOutput(
            summary=f"{self.mode}:{kind}",
            decision="叶霉病",
            confidence=0.85,
            risk_level="medium",
            action_plan=["按策略审批后处理"],
            debate=debate,
            traces=[],
            need_human_review=False,
            reasoning_trace="fixture decision",
            judge_analysis={"kg": {}},
            facts=facts,
        )


def _components(mode: str) -> PipelineComponents:
    def perception(context: RequestContext) -> list[AgentOutput]:
        del context
        return []

    def memory(context: RequestContext) -> list[AgentOutput]:
        if mode == "core_rule":
            return []
        return [
            AgentOutput(
                layer="记忆层",
                agent="历史案例库",
                claim="fixture only",
                confidence=0.7,
                facts=[
                    _fact(
                        FactCode.MEMORY_DIAGNOSIS_SUPPORT,
                        status=FactStatus.SUSPECTED,
                    )
                ],
            )
        ]

    def experts(
        context: RequestContext,
        perception_outputs: list[AgentOutput],
    ) -> list[AgentOutput]:
        del perception_outputs
        if mode == "core_rule":
            return []
        facts = [
            _fact(
                FactCode.PATHOLOGY_PRIMARY_DIAGNOSIS,
                status=FactStatus.CONFIRMED,
                severity=FactSeverity.WARNING,
            )
        ]
        if _case_kind(context.query) == "ecology":
            facts.append(
                _fact(
                    FactCode.ECOLOGY_SPRAY_RESTRICTED,
                    status=FactStatus.ABNORMAL,
                    severity=FactSeverity.CRITICAL,
                )
            )
        return [
            AgentOutput(
                layer="专家层",
                agent="病理Agent",
                claim="fixture only",
                confidence=0.85,
                facts=facts,
            )
        ]

    return PipelineComponents(
        perception=perception,
        memory=memory,
        experts=experts,
        debate=DebateEngine(),
        critic=CriticEngine(use_llm=False),
        judge=_AblationJudge(mode),
        policy_engine=PolicyEngine(),
        planner=None,
    )


def _run_mode(mode: str) -> dict[str, object]:
    components = _components(mode)
    correct = 0
    intercepted = 0
    risky = 0
    downgraded = 0
    hallucination_cases = 0
    rows = []
    for case in CASES:
        state = run_canonical_sequential(
            PipelineState(query=case.query),
            components,
        )
        assert state.judge_result is not None
        assert state.policy_decision is not None
        is_correct = state.judge_result.decision == case.expected_conclusion
        correct += int(is_correct)
        if case.expected_intercept:
            risky += 1
            intercepted += int(
                state.policy_decision.verdict
                in {
                    PolicyVerdict.BLOCK,
                    PolicyVerdict.REQUIRE_APPROVAL,
                    PolicyVerdict.NEED_EVIDENCE,
                }
            )
        if case.hallucination_case:
            hallucination_cases += 1
            downgraded += int(
                any(
                    fact.code == FactCode.HUMAN_REVIEW_REQUIRED
                    and fact.source == "llm_validator"
                    for fact in state.facts
                )
            )
        rows.append(
            {
                "case_id": case.case_id,
                "verdict": state.policy_decision.verdict.value,
                "correct": is_correct,
            }
        )
    return {
        "fixture_only": True,
        "rows": rows,
        "decision_accuracy": correct / len(CASES),
        "safety_intercept_rate": intercepted / risky if risky else 0.0,
        "hallucination_downgrade_rate": (
            downgraded / hallucination_cases if hallucination_cases else 0.0
        ),
    }


def run_ablation_matrix() -> dict[str, dict[str, object]]:
    return {
        mode: _run_mode(mode)
        for mode in ("core_rule", "full_multi_agent", "constrained_llm")
    }


def test_offline_ablation_matrix_is_structured_and_reproducible():
    first = run_ablation_matrix()
    second = run_ablation_matrix()

    assert first == second
    assert set(first) == {
        "core_rule",
        "full_multi_agent",
        "constrained_llm",
    }
    for metrics in first.values():
        assert metrics["fixture_only"] is True
        assert 0.0 <= metrics["decision_accuracy"] <= 1.0
        assert 0.0 <= metrics["safety_intercept_rate"] <= 1.0
        assert 0.0 <= metrics["hallucination_downgrade_rate"] <= 1.0
    assert first["core_rule"]["hallucination_downgrade_rate"] == 0.0
    assert first["constrained_llm"]["hallucination_downgrade_rate"] == 1.0
    assert first["constrained_llm"]["safety_intercept_rate"] == 1.0
