from __future__ import annotations

from collections import Counter

import pytest

from acis.core.evidence_fetcher import EvidenceFetcherRegistry
from acis.core.pipeline import (
    PipelineComponents,
    PipelineState,
    run_canonical_sequential,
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
from acis.policy import EvidenceRequest, PolicyEngine, PolicyVerdict
from acis.reasoning.debate.critic import CriticEngine
from acis.reasoning.debate.engine import DebateEngine

QUERY = "温室A番茄今天需要浇水吗"


def _stale_fact() -> StructuredFact:
    return StructuredFact(
        fact_id="sensor:gh-a:sensor.data_stale",
        code=FactCode.SENSOR_DATA_STALE,
        source="sensor_agent",
        subject="gh-a",
        status=FactStatus.ABNORMAL,
        severity=FactSeverity.WARNING,
        value=True,
        confidence=0.9,
    )


def _soil_fact() -> StructuredFact:
    return StructuredFact(
        fact_id="fixture:soil_low",
        code=FactCode.SOIL_MOISTURE_LOW,
        source="cultivation_agent",
        subject="gh-a",
        status=FactStatus.ABNORMAL,
        severity=FactSeverity.WARNING,
        value=28.0,
        confidence=0.9,
    )


class _IrrigationJudge:
    def __init__(self):
        self.calls = 0

    def run(self, context, outputs, debate, debate_round=1):
        del context, outputs, debate_round
        self.calls += 1
        return DecisionOutput(
            summary="irrigation action",
            decision="建议灌溉",
            confidence=0.9,
            risk_level="medium",
            action_plan=["按策略审批后灌溉"],
            debate=debate,
            traces=[],
            reasoning_trace="fixture",
            judge_analysis={"kg": {}},
            facts=[
                StructuredFact(
                    fact_id="judge:irrigation",
                    code=FactCode.ACTION_RECOMMENDED,
                    source="rules_judge",
                    subject="gh-a",
                    status=FactStatus.CONFIRMED,
                    recommended_action=ActionCode.IRRIGATION,
                    confidence=0.9,
                )
            ],
        )


class _Harness:
    def __init__(self, components: PipelineComponents):
        self.components = components

    def _pipeline_components(self) -> PipelineComponents:
        return self.components


def _components(
    calls: Counter[str],
    registry: EvidenceFetcherRegistry,
) -> PipelineComponents:
    judge = _IrrigationJudge()
    calls["judge_object"] = 0

    def perception_module(name: str):
        def run(context: RequestContext) -> list[AgentOutput]:
            del context
            calls[f"perception:{name}"] += 1
            if name == "sensor":
                return [
                    AgentOutput(
                        layer="感知层",
                        agent="传感器Agent",
                        claim="stale fixture",
                        confidence=0.9,
                        facts=[_stale_fact()],
                    )
                ]
            return []

        return run

    def memory_module(name: str):
        def run(context: RequestContext) -> list[AgentOutput]:
            del context
            calls[f"memory:{name}"] += 1
            return []

        return run

    def expert_module(name: str):
        def run(
            context: RequestContext,
            perception_outputs: list[AgentOutput],
            expert_outputs: list[AgentOutput],
        ) -> list[AgentOutput]:
            del context, perception_outputs, expert_outputs
            calls[f"experts:{name}"] += 1
            if name == "cultivation":
                return [
                    AgentOutput(
                        layer="专家层",
                        agent="栽培Agent",
                        claim="soil fixture",
                        confidence=0.9,
                        facts=[_soil_fact()],
                    )
                ]
            return []

        return run

    class CountingJudge:
        def run(self, context, outputs, debate, debate_round=1):
            calls["judge"] += 1
            return judge.run(
                context,
                outputs,
                debate,
                debate_round=debate_round,
            )

    return PipelineComponents(
        perception=lambda context: [],
        memory=lambda context: [],
        experts=lambda context, outputs: [],
        debate=DebateEngine(),
        critic=CriticEngine(use_llm=False),
        judge=CountingJudge(),
        policy_engine=PolicyEngine(),
        perception_modules={
            name: perception_module(name)
            for name in ("vision", "sensor", "weather")
        },
        memory_modules={
            name: memory_module(name)
            for name in ("rag", "kg", "case_memory", "outcome")
        },
        expert_modules={
            name: expert_module(name)
            for name in (
                "pathology",
                "meteorology",
                "cultivation",
                "economy",
                "ecology",
            )
        },
        dispatch_mode="selective",
        evidence_fetcher=registry,
    )


def _run(mode: str, registry: EvidenceFetcherRegistry):
    calls: Counter[str] = Counter()
    components = _components(calls, registry)
    if mode == "sequential":
        state = run_canonical_sequential(
            PipelineState(query=QUERY),
            components,
        )
    else:
        graph = compile_workflow(_Harness(components))
        final = graph.invoke({"query": QUERY, "image_path": None})
        state = final["pipeline_state"]
    return state, calls


@pytest.mark.parametrize("mode", ["sequential", "graph"])
def test_fresh_fact_enables_round_two_and_policy_allow(mode):
    old = _stale_fact()

    def fetch(_request: EvidenceRequest):
        return [
            StructuredFact(
                fact_id="fetch:gh-a:fresh-stale-resolution",
                code=FactCode.SENSOR_DATA_STALE,
                source="test_fetcher",
                subject="gh-a",
                status=FactStatus.NORMAL,
                value=False,
                confidence=0.95,
            )
        ]

    registry = EvidenceFetcherRegistry()
    registry.register(FactCode.SENSOR_DATA_STALE, fetch)
    state, calls = _run(mode, registry)

    assert state.round_index == 2
    assert state.last_round_new_facts == 1
    assert state.evidence_fetch_log
    assert state.policy_decision is not None
    assert state.policy_decision.verdict == PolicyVerdict.ALLOW
    assert [request.tool_name for request in state.policy_decision.approved_requests] == [
        "irrigation_control"
    ]
    assert calls["experts:cultivation"] == 2
    assert calls["experts:meteorology"] == 2
    assert calls["experts:ecology"] == 2
    assert calls["perception:sensor"] == 1
    assert old.fact_id in state.superseded_fact_ids
    assert any(
        fact.code == FactCode.SENSOR_DATA_STALE
        and fact.status == FactStatus.NORMAL
        for fact in state.facts
    )


@pytest.mark.parametrize("mode", ["sequential", "graph"])
def test_duplicate_or_empty_fetch_does_not_rerun_experts(mode):
    duplicate = _stale_fact()
    registry = EvidenceFetcherRegistry()
    registry.register(
        FactCode.SENSOR_DATA_STALE,
        lambda _request: [duplicate],
    )

    state, calls = _run(mode, registry)

    assert state.round_index == 2
    assert state.last_round_new_facts == 0
    assert state.policy_decision is not None
    assert state.policy_decision.verdict == PolicyVerdict.NEED_EVIDENCE
    assert calls["experts:cultivation"] == 1
    assert calls["experts:meteorology"] == 1
    assert calls["experts:ecology"] == 1
    assert calls["perception:sensor"] == 1


@pytest.mark.parametrize("mode", ["sequential", "graph"])
def test_rebuttal_round_is_capped_even_if_gap_remains(mode):
    def still_stale(_request: EvidenceRequest):
        return [
            StructuredFact(
                fact_id="fetch:gh-a:still-stale",
                code=FactCode.SENSOR_DATA_STALE,
                source="test_fetcher",
                subject="gh-a",
                status=FactStatus.ABNORMAL,
                severity=FactSeverity.WARNING,
                value=True,
                confidence=0.8,
            )
        ]

    registry = EvidenceFetcherRegistry()
    registry.register(FactCode.SENSOR_DATA_STALE, still_stale)
    state, calls = _run(mode, registry)

    assert state.round_index == 2
    assert state.last_round_new_facts == 1
    assert state.policy_decision is not None
    assert state.policy_decision.verdict == PolicyVerdict.NEED_EVIDENCE
    assert calls["experts:cultivation"] == 2
    assert sum(
        item.startswith("evidence_fetch:")
        for item in state.trace
    ) == 1
