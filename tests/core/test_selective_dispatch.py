from __future__ import annotations

from collections import Counter
from typing import Any

from acis.core.dispatch import build_dispatch_plan
from acis.core.orchestrator import AgentOrchestrator
from acis.core.pipeline import (
    PipelineComponents,
    PipelineState,
    resolve_context,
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
from acis.policy import PolicyEngine, PolicyVerdict
from acis.reasoning.debate.critic import CriticEngine
from acis.reasoning.debate.engine import DebateEngine


def _fact(
    code: FactCode,
    *,
    status: FactStatus,
    action: ActionCode | None = None,
    severity: FactSeverity = FactSeverity.INFO,
) -> StructuredFact:
    return StructuredFact(
        fact_id=f"dispatch:{code.value}:{action.value if action else 'none'}",
        code=code,
        source="dispatch_test",
        subject="gh-a",
        status=status,
        severity=severity,
        recommended_action=action,
        confidence=0.85,
    )


class _NoopJudge:
    def run(self, context, outputs, debate, debate_round=1):
        del context, outputs, debate_round
        return DecisionOutput(
            summary="no action",
            decision="仅监测",
            confidence=0.8,
            risk_level="low",
            action_plan=["继续监测"],
            debate=debate,
            traces=[],
            reasoning_trace="fixture",
            judge_analysis={"kg": {}},
            facts=[],
        )


class _SensorCheckJudge:
    def run(self, context, outputs, debate, debate_round=1):
        del context, outputs, debate_round
        return DecisionOutput(
            summary="sensor check",
            decision="传感器复核",
            confidence=0.9,
            risk_level="low",
            action_plan=["复核传感器"],
            debate=debate,
            traces=[],
            reasoning_trace="fixture",
            judge_analysis={"kg": {}},
            facts=[
                _fact(
                    FactCode.ACTION_RECOMMENDED,
                    status=FactStatus.CONFIRMED,
                    action=ActionCode.SENSOR_CHECK,
                )
            ],
        )


def _module_components(
    calls: Counter[str],
    *,
    sensor_fact: StructuredFact | None = None,
    judge: Any | None = None,
    mode: str = "selective",
) -> PipelineComponents:
    def perception_module(name: str):
        def run(context: RequestContext) -> list[AgentOutput]:
            del context
            calls[name] += 1
            if name == "sensor" and sensor_fact is not None:
                return [
                    AgentOutput(
                        layer="感知层",
                        agent="传感器Agent",
                        claim="fixture",
                        confidence=0.8,
                        facts=[sensor_fact],
                    )
                ]
            return []

        return run

    def memory_module(name: str):
        def run(context: RequestContext) -> list[AgentOutput]:
            del context
            calls[name] += 1
            return []

        return run

    def expert_module(name: str):
        def run(
            context: RequestContext,
            perception_outputs: list[AgentOutput],
            expert_outputs: list[AgentOutput],
        ) -> list[AgentOutput]:
            del context, perception_outputs, expert_outputs
            calls[name] += 1
            return []

        return run

    return PipelineComponents(
        perception=lambda context: [],
        memory=lambda context: [],
        experts=lambda context, perception_outputs: [],
        debate=DebateEngine(),
        critic=CriticEngine(use_llm=False),
        judge=judge or _NoopJudge(),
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
        dispatch_mode=mode,  # type: ignore[arg-type]
    )


def test_monitor_dispatch_skips_pathology_memory_and_economy():
    query = "温室A番茄当前状态怎么样"
    context = resolve_context(query)
    plan = build_dispatch_plan(context, mode="selective")
    assert plan.perception_modules == ("sensor",)
    assert plan.memory_modules == ()
    assert plan.expert_modules == ("meteorology",)

    calls: Counter[str] = Counter()
    state = run_canonical_sequential(
        PipelineState(query=query),
        _module_components(calls),
    )
    assert calls == Counter({"sensor": 1, "meteorology": 1})
    assert state.dispatch_plan == plan
    assert state.executed_modules == [
        "perception:sensor",
        "experts:meteorology",
    ]


def test_irrigation_intent_cannot_trim_safety_ecology():
    query = "温室A番茄今天需要浇水吗"
    context = resolve_context(query)
    plan = build_dispatch_plan(context, mode="selective")

    assert "ecology" in plan.expert_modules
    assert "pathology" not in plan.expert_modules
    assert "economy" not in plan.expert_modules

    calls: Counter[str] = Counter()
    run_canonical_sequential(
        PipelineState(query=query),
        _module_components(calls),
    )
    assert calls["ecology"] == 1
    assert calls["pathology"] == 0
    assert calls["economy"] == 0


class _WorkflowHarness:
    def __init__(self, components: PipelineComponents):
        self.components = components

    def _pipeline_components(self) -> PipelineComponents:
        return self.components


def test_selective_graph_and_sequential_share_modules_and_policy():
    query = "温室A番茄当前状态怎么样"
    sensor_fact = _fact(
        FactCode.SENSOR_ANOMALY,
        status=FactStatus.ABNORMAL,
        severity=FactSeverity.WARNING,
    )

    seq_calls: Counter[str] = Counter()
    seq_state = run_canonical_sequential(
        PipelineState(query=query),
        _module_components(
            seq_calls,
            sensor_fact=sensor_fact,
            judge=_SensorCheckJudge(),
        ),
    )

    graph_calls: Counter[str] = Counter()
    components = _module_components(
        graph_calls,
        sensor_fact=sensor_fact,
        judge=_SensorCheckJudge(),
    )
    graph = compile_workflow(_WorkflowHarness(components))
    final_state = graph.invoke({"query": query, "image_path": None})
    graph_state = final_state["pipeline_state"]

    assert seq_calls == graph_calls == Counter({"sensor": 1, "meteorology": 1})
    assert seq_state.executed_modules == graph_state.executed_modules
    assert [fact.fact_id for fact in seq_state.facts] == [
        fact.fact_id for fact in graph_state.facts
    ]
    assert seq_state.policy_decision == graph_state.policy_decision
    assert seq_state.policy_decision is not None
    assert seq_state.policy_decision.verdict == PolicyVerdict.ALLOW
    assert [request.tool_name for request in seq_state.policy_decision.approved_requests] == [
        "sensor_verify"
    ]


def test_orchestrator_legacy_adapters_use_selective_dispatch(monkeypatch):
    monkeypatch.setenv("ACIS_ENABLE_PLANNER", "0")
    monkeypatch.setenv("AGRI_AI_PERSIST", "0")
    monkeypatch.setenv("AGRI_AI_KG_BACKEND", "memory")
    monkeypatch.setenv("AGRI_AI_RAG_BACKEND", "memory")
    orchestrator = AgentOrchestrator(use_langgraph=False)
    calls: Counter[str] = Counter()
    agent_names = (
        "vision_agent",
        "sensor_agent",
        "weather_agent",
        "rag_agent",
        "knowledge_graph_agent",
        "case_memory_agent",
        "outcome_agent",
        "pathology_agent",
        "meteorology_agent",
        "cultivation_agent",
        "economic_agent",
        "ecology_agent",
    )
    for attr in agent_names:
        agent = getattr(orchestrator, attr)
        original = agent.run

        def counted(*args, _name=attr, _original=original, **kwargs):
            calls[_name] += 1
            return _original(*args, **kwargs)

        monkeypatch.setattr(agent, "run", counted)

    orchestrator.run("温室A番茄当前状态怎么样")

    assert calls == Counter(
        {
            "sensor_agent": 1,
            "meteorology_agent": 1,
        }
    )
