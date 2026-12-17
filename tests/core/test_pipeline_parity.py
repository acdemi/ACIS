from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from acis.core.orchestrator import AgentOrchestrator
from acis.core.pipeline import (
    PipelineComponents,
    PipelineState,
    run_canonical_sequential,
    should_trigger_rebuttal,
)
from acis.core.types import (
    ActionCode,
    AgentOutput,
    DecisionOutput,
    FactCode,
    FactSeverity,
    FactStatus,
    RequestContext,
    StructuredFact,
)
from acis.core.workflow import compile_workflow
from acis.policy import PolicyEngine, PolicyVerdict
from acis.reasoning.debate.critic import CriticEngine
from acis.reasoning.debate.engine import DebateEngine


def _fact(
    code: FactCode,
    *,
    status: FactStatus,
    severity: FactSeverity = FactSeverity.INFO,
    action: ActionCode | None = None,
) -> StructuredFact:
    return StructuredFact(
        fact_id=f"test:{code.value}:{action.value if action else 'none'}",
        code=code,
        source="test",
        subject="gh-a",
        status=status,
        severity=severity,
        recommended_action=action,
        confidence=0.9,
    )


class _StubJudge:
    def __init__(self, scenario: str):
        self.scenario = scenario

    def run(
        self,
        context: RequestContext,
        outputs: list[AgentOutput],
        debate,
        debate_round: int = 1,
    ) -> DecisionOutput:
        del context, outputs, debate_round
        facts = {
            "ALLOW": [
                _fact(
                    FactCode.ACTION_RECOMMENDED,
                    status=FactStatus.CONFIRMED,
                    action=ActionCode.SENSOR_CHECK,
                )
            ],
            "BLOCK": [
                _fact(
                    FactCode.ACTION_RECOMMENDED,
                    status=FactStatus.CONFIRMED,
                    action=ActionCode.SPRAY,
                )
            ],
            "APPROVAL": [
                _fact(
                    FactCode.ACTION_RECOMMENDED,
                    status=FactStatus.CONFIRMED,
                    action=ActionCode.SPRAY,
                ),
                _fact(
                    FactCode.HUMAN_REVIEW_REQUIRED,
                    status=FactStatus.CONFIRMED,
                    severity=FactSeverity.WARNING,
                ),
            ],
            "EVIDENCE_GAP": [
                _fact(
                    FactCode.ACTION_RECOMMENDED,
                    status=FactStatus.CONFIRMED,
                    action=ActionCode.SENSOR_CHECK,
                ),
                _fact(
                    FactCode.DEBATE_EVIDENCE_GAP,
                    status=FactStatus.INSUFFICIENT,
                    severity=FactSeverity.WARNING,
                ),
            ],
        }[self.scenario]
        return DecisionOutput(
            summary=f"{self.scenario} decision",
            decision=f"{self.scenario} conclusion",
            confidence=0.72,
            risk_level="medium",
            action_plan=["test action"],
            debate=debate,
            traces=[],
            judge_mode="rules",
            need_human_review=self.scenario == "APPROVAL",
            reasoning_trace="stub",
            judge_analysis={"kg": {}},
            facts=facts,
        )


def _components(scenario: str) -> tuple[PipelineComponents, dict[str, int]]:
    counts = {
        "perception": 0,
        "memory": 0,
        "experts": 0,
        "pathology": 0,
        "meteorology": 0,
        "cultivation": 0,
    }

    def perception(context: RequestContext) -> list[AgentOutput]:
        del context
        counts["perception"] += 1
        if scenario in {"ALLOW", "EVIDENCE_GAP"}:
            return [
                AgentOutput(
                    layer="感知层",
                    agent="传感器Agent",
                    claim="display only",
                    confidence=0.8,
                    facts=[
                        _fact(
                            FactCode.SENSOR_ANOMALY,
                            status=FactStatus.ABNORMAL,
                            severity=FactSeverity.WARNING,
                        )
                    ],
                )
            ]
        return []

    def memory(context: RequestContext) -> list[AgentOutput]:
        del context
        counts["memory"] += 1
        return []

    def experts(
        context: RequestContext,
        perception_outputs: list[AgentOutput],
    ) -> list[AgentOutput]:
        del context, perception_outputs
        counts["experts"] += 1
        counts["pathology"] += 1
        counts["meteorology"] += 1
        counts["cultivation"] += 1
        if scenario == "BLOCK":
            return [
                AgentOutput(
                    layer="专家层",
                    agent="生态Agent",
                    claim="display only",
                    confidence=0.8,
                    facts=[
                        _fact(
                            FactCode.ECOLOGY_SPRAY_RESTRICTED,
                            status=FactStatus.ABNORMAL,
                            severity=FactSeverity.CRITICAL,
                        )
                    ],
                )
            ]
        if scenario == "APPROVAL":
            return [
                AgentOutput(
                    layer="专家层",
                    agent="病理Agent",
                    claim="display only",
                    confidence=0.8,
                    facts=[
                        _fact(
                            FactCode.PATHOLOGY_PRIMARY_DIAGNOSIS,
                            status=FactStatus.CONFIRMED,
                            severity=FactSeverity.WARNING,
                        )
                    ],
                )
            ]
        return []

    components = PipelineComponents(
        perception=perception,
        memory=memory,
        experts=experts,
        debate=DebateEngine(),
        critic=CriticEngine(use_llm=False),
        judge=_StubJudge(scenario),
        policy_engine=PolicyEngine(),
        planner=None,
    )
    return components, counts


class _RaisingGraph:
    def invoke(self, values):
        del values
        raise RuntimeError("forced graph failure")


def _run_orchestrator(
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
    mode: str,
    query: str,
) -> tuple[PipelineState, DecisionOutput, dict[str, int]]:
    monkeypatch.setenv("ACIS_ENABLE_PLANNER", "0")
    monkeypatch.setenv("AGRI_AI_PERSIST", "0")
    components, counts = _components(scenario)
    orchestrator = AgentOrchestrator(use_langgraph=mode != "sequential")
    orchestrator._pipeline_components = lambda: components  # type: ignore[method-assign]
    if mode == "graph":
        orchestrator._compiled_graph = compile_workflow(orchestrator)
    elif mode == "fallback":
        orchestrator._compiled_graph = _RaisingGraph()  # type: ignore[assignment]
    else:
        orchestrator._compiled_graph = None
    decision = orchestrator.run(query)
    assert orchestrator.last_pipeline_state is not None
    return orchestrator.last_pipeline_state, decision, counts


def _facts_signature(state: PipelineState) -> tuple[dict, ...]:
    assert state.policy_decision is not None
    ordered = sorted(
        state.facts,
        key=lambda fact: (fact.fact_id, fact.code.value),
    )
    return tuple(dataclasses.asdict(fact) for fact in ordered)


def _decision_signature(decision: DecisionOutput) -> tuple:
    return (
        decision.decision,
        decision.confidence,
        decision.risk_level,
        decision.need_human_review,
    )


@pytest.mark.parametrize(
    ("scenario", "expected_verdict"),
    [
        ("ALLOW", PolicyVerdict.ALLOW),
        ("AMBIGUOUS", PolicyVerdict.NEED_EVIDENCE),
        ("BLOCK", PolicyVerdict.BLOCK),
        ("APPROVAL", PolicyVerdict.REQUIRE_APPROVAL),
    ],
)
def test_dual_track_and_fallback_parity(
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
    expected_verdict: PolicyVerdict,
):
    query = (
        "温室A里的黄瓜怎么了"
        if scenario == "AMBIGUOUS"
        else "温室A番茄叶片有霉层，如何处理？"
    )
    snapshots = []
    for mode in ("graph", "sequential", "fallback"):
        state, decision, _ = _run_orchestrator(
            monkeypatch,
            scenario,
            mode,
            query,
        )
        policy = state.policy_decision
        assert policy is not None
        assert policy.verdict == expected_verdict
        snapshots.append(
            (
                _facts_signature(state),
                policy.verdict,
                policy.approved_requests,
                policy.pending_proposals,
                _decision_signature(decision),
            )
        )
    assert snapshots[0] == snapshots[1] == snapshots[2]


def test_no_empty_rebuttal_when_confidence_in_middle_band(
    monkeypatch: pytest.MonkeyPatch,
):
    state, decision, counts = _run_orchestrator(
        monkeypatch,
        "EVIDENCE_GAP",
        "sequential",
        "温室A番茄当前异常怎么处理？",
    )
    assert 0.6 <= decision.confidence <= 0.85
    assert counts["experts"] == 1
    assert counts["pathology"] == counts["meteorology"] == counts["cultivation"] == 1
    assert state.round_index == 1
    assert should_trigger_rebuttal(state) is False
    assert state.policy_decision is not None
    assert state.policy_decision.verdict in {
        PolicyVerdict.NEED_EVIDENCE,
        PolicyVerdict.REQUIRE_APPROVAL,
    }


@pytest.mark.parametrize(
    "query",
    [
        "温室A里的黄瓜怎么了",
        "番茄叶片出现黄斑怎么办",
    ],
)
def test_intake_short_circuit_skips_heavy_stages(
    monkeypatch: pytest.MonkeyPatch,
    query: str,
):
    for mode in ("graph", "sequential"):
        state, _, counts = _run_orchestrator(
            monkeypatch,
            "AMBIGUOUS",
            mode,
            query,
        )
        assert counts["perception"] == 0
        assert counts["memory"] == 0
        assert counts["experts"] == 0
        assert state.policy_decision is not None
        assert state.policy_decision.verdict == PolicyVerdict.NEED_EVIDENCE
        assert state.trace[-1] == "policy_gate:need_evidence"


def test_pipeline_runs_without_langgraph_dependency():
    components, _ = _components("ALLOW")
    state = run_canonical_sequential(
        PipelineState(query="温室A番茄当前传感器异常怎么处理？"),
        components,
    )
    assert state.judge_result is not None
    assert state.policy_decision is not None
    assert state.policy_decision.verdict == PolicyVerdict.ALLOW
    source = Path("acis/core/pipeline.py").read_text(encoding="utf-8").lower()
    assert "langgraph" not in source
