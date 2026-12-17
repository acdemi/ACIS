"""Framework-independent canonical ACIS pipeline.

All stage order, state transitions, P0 short-circuiting and policy admission
live here. Framework adapters only invoke these functions.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from acis.core.dispatch import DispatchPlan, build_dispatch_plan
from acis.core.evidence_fetcher import (
    EvidenceFetcherRegistry,
    EvidenceFetchOutcome,
    build_default_evidence_fetcher,
)
from acis.core.facts import FactView
from acis.core.types import (
    AgentOutput,
    DebateResult,
    DecisionOutput,
    RequestContext,
    StructuredFact,
)
from acis.policy import (
    ContextResolutionStatus,
    EvidenceRequest,
    PolicyDecision,
    PolicyEngine,
    ResolvedContext,
)

_EXPLICIT_GREENHOUSE_PATTERNS = (
    re.compile(r"(?<![a-z0-9])gh[-_ ]?([a-z0-9]+)", re.IGNORECASE),
    re.compile(r"(?<![a-z0-9])greenhouse[-_ ]?([a-z0-9]+)", re.IGNORECASE),
    re.compile(r"温室\s*([A-Za-z0-9_-]+)"),
)
_CROP_GREENHOUSE_HINTS = {"黄瓜": "gh-b"}
_INTENT_KEYWORDS = (
    ("irrigate", ("浇水", "灌溉", "滴灌", "水肥")),
    ("alert", ("预警", "报警", "风险", "注意")),
    ("monitor", ("状态", "监测", "数据", "当前")),
    (
        "diagnose",
        (
            "病",
            "斑",
            "霉",
            "虫",
            "枯",
            "异常",
            "诊断",
            "发黄",
            "症状",
            "长势不好",
            "怎么回事",
            "植株不适",
        ),
    ),
)


def _normalise_greenhouse_id(raw: str) -> str:
    suffix = raw.strip().lower().replace("_", "-")
    if suffix.startswith("gh-"):
        return suffix
    return f"gh-{suffix}"


def _extract_crop(query: str) -> str:
    if "玉米" in query or "maize" in query.lower() or "corn" in query.lower():
        return "maize"
    if "小麦" in query or "wheat" in query.lower():
        return "wheat"
    if "甜菜" in query:
        return "sugar_beet"
    if "棉花" in query:
        return "cotton"
    if "黄瓜" in query:
        return "cucumber"
    if "番茄" in query:
        return "tomato"
    return "unknown"


def resolve_intents(query: str) -> tuple[str, ...]:
    intents = tuple(
        intent
        for intent, keywords in _INTENT_KEYWORDS
        if any(keyword in query for keyword in keywords)
    )
    return intents or ("consult",)


def resolve_context(query: str) -> ResolvedContext:
    explicit = tuple(
        dict.fromkeys(
            _normalise_greenhouse_id(match.group(1))
            for pattern in _EXPLICIT_GREENHOUSE_PATTERNS
            for match in pattern.finditer(query)
        )
    )
    crop_hints = tuple(
        greenhouse_id
        for crop, greenhouse_id in _CROP_GREENHOUSE_HINTS.items()
        if crop in query
    )
    crop_id = _extract_crop(query)
    intents = resolve_intents(query)
    if len(explicit) > 1:
        return ResolvedContext(
            greenhouse_id=explicit[0],
            resolution_status=ContextResolutionStatus.AMBIGUOUS,
            conflict_reason=f"问题同时包含多个显式温室：{', '.join(explicit)}",
            crop_id=crop_id,
            intents=intents,
        )
    if explicit:
        greenhouse_id = explicit[0]
        conflicting_hints = tuple(item for item in crop_hints if item != greenhouse_id)
        if conflicting_hints:
            return ResolvedContext(
                greenhouse_id=greenhouse_id,
                resolution_status=ContextResolutionStatus.AMBIGUOUS,
                conflict_reason=(
                    f"显式温室 {greenhouse_id} 与作物别名暗示的温室 "
                    f"{', '.join(conflicting_hints)} 冲突"
                ),
                crop_id=crop_id,
                intents=intents,
            )
        return ResolvedContext(
            greenhouse_id=greenhouse_id,
            resolution_status=ContextResolutionStatus.RESOLVED,
            crop_id=crop_id,
            intents=intents,
        )
    if crop_hints:
        return ResolvedContext(
            greenhouse_id=crop_hints[0],
            resolution_status=ContextResolutionStatus.RESOLVED,
            crop_id=crop_id,
            intents=intents,
        )
    return ResolvedContext(
        greenhouse_id=None,
        resolution_status=ContextResolutionStatus.UNKNOWN,
        conflict_reason="未能从问题中识别温室编号或可解析的温室别名",
        crop_id=crop_id,
        intents=intents,
    )


def request_context_from_resolved(
    resolved: ResolvedContext,
    *,
    query: str,
    image_path: str | None = None,
) -> RequestContext:
    intents = resolved.intents or ("consult",)
    return RequestContext(
        query=query,
        greenhouse_id=resolved.greenhouse_id,
        crop=resolved.crop_id or "unknown",
        image_path=image_path,
        intent=intents[0],
        intents=intents,
        resolution_status=resolved.resolution_status.value,
        resolution_conflict_reason=resolved.conflict_reason,
    )


@dataclass
class PipelineState:
    query: str
    image_path: str | None = None
    context: ResolvedContext | None = None
    request_context: RequestContext | None = None
    perception_outputs: list[AgentOutput] = field(default_factory=list)
    memory_outputs: list[AgentOutput] = field(default_factory=list)
    expert_outputs: list[AgentOutput] = field(default_factory=list)
    facts: list[StructuredFact] = field(default_factory=list)
    debate_result: DebateResult | None = None
    critic_result: DebateResult | None = None
    judge_result: DecisionOutput | None = None
    execution_plan: Any | None = None
    evidence_requests: list[EvidenceRequest] = field(default_factory=list)
    policy_decision: PolicyDecision | None = None
    round_index: int = 1
    trace: list[str] = field(default_factory=list)
    dispatch_plan: DispatchPlan | None = None
    executed_modules: list[str] = field(default_factory=list)
    fetched_facts: list[StructuredFact] = field(default_factory=list)
    superseded_fact_ids: set[str] = field(default_factory=set)
    last_round_new_facts: int = 0
    evidence_fetch_log: list[EvidenceFetchOutcome] = field(default_factory=list)


@dataclass
class PipelineComponents:
    perception: Callable[[RequestContext], list[AgentOutput]]
    memory: Callable[[RequestContext], list[AgentOutput]]
    experts: Callable[[RequestContext, list[AgentOutput]], list[AgentOutput]]
    debate: Any
    critic: Any
    judge: Any
    policy_engine: PolicyEngine
    planner: Any | None = None
    perception_modules: dict[str, Callable[[RequestContext], list[AgentOutput]]] = field(
        default_factory=dict
    )
    memory_modules: dict[str, Callable[[RequestContext], list[AgentOutput]]] = field(
        default_factory=dict
    )
    expert_modules: dict[
        str,
        Callable[
            [RequestContext, list[AgentOutput], list[AgentOutput]],
            list[AgentOutput],
        ],
    ] = field(default_factory=dict)
    dispatch_mode: Literal["selective", "full", "baseline"] = "selective"
    evidence_fetcher: EvidenceFetcherRegistry | None = None


def _as_output_list(value: Any) -> list[AgentOutput]:
    if isinstance(value, AgentOutput):
        return [value]
    return list(value or ())


def _legacy_owner(components: PipelineComponents) -> Any | None:
    owner = getattr(components.perception, "__self__", None)
    return owner


def _perception_modules(
    components: PipelineComponents,
) -> dict[str, Callable[[RequestContext], list[AgentOutput]]] | None:
    if components.perception_modules:
        return components.perception_modules
    owner = _legacy_owner(components)
    if owner is None or not hasattr(owner, "_run_agent"):
        return None
    agent_map = {
        "vision": "vision_agent",
        "sensor": "sensor_agent",
        "weather": "weather_agent",
    }
    if not all(hasattr(owner, attr) for attr in agent_map.values()):
        return None
    return {
        name: (
            lambda context, agent=getattr(owner, attr): [
                owner._run_agent(agent, context, layer="感知层")
            ]
        )
        for name, attr in agent_map.items()
    }


def _memory_modules(
    components: PipelineComponents,
) -> dict[str, Callable[[RequestContext], list[AgentOutput]]] | None:
    if components.memory_modules:
        return components.memory_modules
    owner = _legacy_owner(components)
    if owner is None or not hasattr(owner, "_run_agent"):
        return None
    agent_map = {
        "rag": "rag_agent",
        "kg": "knowledge_graph_agent",
        "case_memory": "case_memory_agent",
        "outcome": "outcome_agent",
    }
    if not all(hasattr(owner, attr) for attr in agent_map.values()):
        return None
    return {
        name: (
            lambda context, agent=getattr(owner, attr): [
                owner._run_agent(agent, context, layer="记忆层")
            ]
        )
        for name, attr in agent_map.items()
    }


def _expert_modules(
    components: PipelineComponents,
) -> dict[
    str,
    Callable[
        [RequestContext, list[AgentOutput], list[AgentOutput]],
        list[AgentOutput],
    ],
] | None:
    if components.expert_modules:
        return components.expert_modules
    owner = _legacy_owner(components)
    if owner is None or not hasattr(owner, "_run_agent"):
        return None
    required = (
        "pathology_agent",
        "meteorology_agent",
        "cultivation_agent",
        "economic_agent",
        "ecology_agent",
    )
    if not all(hasattr(owner, attr) for attr in required):
        return None

    def sensor_output(perception_outputs: list[AgentOutput]) -> AgentOutput | None:
        return next(
            (
                output
                for output in perception_outputs
                if output.agent == "传感器Agent"
            ),
            None,
        )

    def pathology(
        context: RequestContext,
        perception_outputs: list[AgentOutput],
        _expert_outputs: list[AgentOutput],
    ) -> list[AgentOutput]:
        sensor = sensor_output(perception_outputs)
        if sensor is None:
            return []
        return [
            owner._run_agent(
                owner.pathology_agent,
                context,
                sensor,
                layer="专家层",
            )
        ]

    def meteorology(
        context: RequestContext,
        _perception_outputs: list[AgentOutput],
        _expert_outputs: list[AgentOutput],
    ) -> list[AgentOutput]:
        return [
            owner._run_agent(
                owner.meteorology_agent,
                context,
                layer="专家层",
            )
        ]

    def cultivation(
        context: RequestContext,
        perception_outputs: list[AgentOutput],
        _expert_outputs: list[AgentOutput],
    ) -> list[AgentOutput]:
        sensor = sensor_output(perception_outputs)
        if sensor is None:
            return []
        return [
            owner._run_agent(
                owner.cultivation_agent,
                context,
                sensor,
                layer="专家层",
            )
        ]

    def economy(
        context: RequestContext,
        _perception_outputs: list[AgentOutput],
        expert_outputs: list[AgentOutput],
    ) -> list[AgentOutput]:
        pathology_output = next(
            (item for item in expert_outputs if item.agent == "病理Agent"),
            None,
        )
        cultivation_output = next(
            (item for item in expert_outputs if item.agent == "栽培Agent"),
            None,
        )
        if pathology_output is None or cultivation_output is None:
            return []
        return [
            owner._run_agent(
                owner.economic_agent,
                context,
                pathology_output,
                cultivation_output,
                layer="专家层",
            )
        ]

    def ecology(
        context: RequestContext,
        _perception_outputs: list[AgentOutput],
        expert_outputs: list[AgentOutput],
    ) -> list[AgentOutput]:
        return [
            owner._run_agent(
                owner.ecology_agent,
                context,
                expert_outputs,
                layer="专家层",
            )
        ]

    return {
        "pathology": pathology,
        "meteorology": meteorology,
        "cultivation": cultivation,
        "economy": economy,
        "ecology": ecology,
    }


def is_context_resolved(state: PipelineState) -> bool:
    return bool(
        state.context is not None
        and state.context.resolution_status == ContextResolutionStatus.RESOLVED
    )


def _evidence_fetcher(
    components: PipelineComponents | None = None,
) -> EvidenceFetcherRegistry:
    if components is not None and components.evidence_fetcher is not None:
        return components.evidence_fetcher
    return build_default_evidence_fetcher()


def _has_executable_evidence_request(
    state: PipelineState,
    components: PipelineComponents | None = None,
) -> bool:
    registry = _evidence_fetcher(components)
    return any(
        registry.can_handle(request)
        for request in state.evidence_requests
    )


def should_fetch_evidence(
    state: PipelineState,
    components: PipelineComponents | None = None,
) -> bool:
    """Gate the single optional fetch attempt."""

    return bool(
        state.round_index < 2
        and state.evidence_requests
        and _has_executable_evidence_request(state, components)
    )


def should_trigger_rebuttal(
    state: PipelineState,
    components: PipelineComponents | None = None,
) -> bool:
    """Allow round 2 only after a fetch produced genuinely new facts."""

    return bool(
        state.round_index <= 2
        and state.last_round_new_facts > 0
        and state.evidence_requests
        and _has_executable_evidence_request(state, components)
    )


def _all_outputs(state: PipelineState) -> list[AgentOutput]:
    return [
        *state.perception_outputs,
        *state.memory_outputs,
        *state.expert_outputs,
    ]


def _refresh_facts(state: PipelineState) -> None:
    groups: list[list[StructuredFact]] = [
        *(output.facts for output in _all_outputs(state)),
    ]
    groups.append(state.fetched_facts)
    if state.debate_result is not None:
        groups.append(state.debate_result.facts)
    if state.critic_result is not None:
        groups.append(state.critic_result.facts)
    if state.judge_result is not None:
        groups.append(state.judge_result.facts)
    if state.execution_plan is not None:
        groups.append(list(getattr(state.execution_plan, "facts", ())))
    merged: dict[str, StructuredFact] = {}
    for group in groups:
        for fact in group:
            if fact.fact_id in state.superseded_fact_ids:
                continue
            merged.setdefault(fact.fact_id, fact)
    state.facts = list(merged.values())


def _trace(state: PipelineState, stage: str) -> None:
    state.trace.append(stage)


def step_intake(
    state: PipelineState, components: PipelineComponents | None = None
) -> PipelineState:
    if state.context is None:
        state.context = resolve_context(state.query)
    state.request_context = request_context_from_resolved(
        state.context,
        query=state.query,
        image_path=state.image_path,
    )
    state.round_index = max(1, state.round_index)
    if components is not None:
        state.dispatch_plan = build_dispatch_plan(
            state.context,
            mode=components.dispatch_mode,
        )
    _trace(state, f"intake:{state.context.resolution_status.value}")
    return state


def step_perception(
    state: PipelineState, components: PipelineComponents
) -> PipelineState:
    assert state.request_context is not None
    plan = state.dispatch_plan or build_dispatch_plan(
        state.context,
        mode=components.dispatch_mode,
    )
    module_map = _perception_modules(components)
    outputs: list[AgentOutput] = []
    if module_map is None:
        outputs = list(components.perception(state.request_context))
        state.executed_modules.append("perception:legacy")
    else:
        for name in plan.perception_modules:
            outputs.extend(
                _as_output_list(module_map[name](state.request_context))
            )
            state.executed_modules.append(f"perception:{name}")
    state.perception_outputs = outputs
    _refresh_facts(state)
    _trace(state, "perception")
    return state


def step_memory(
    state: PipelineState, components: PipelineComponents
) -> PipelineState:
    assert state.request_context is not None
    plan = state.dispatch_plan or build_dispatch_plan(
        state.context,
        mode=components.dispatch_mode,
    )
    module_map = _memory_modules(components)
    outputs: list[AgentOutput] = []
    if module_map is None:
        outputs = list(components.memory(state.request_context))
        state.executed_modules.append("memory:legacy")
    else:
        for name in plan.memory_modules:
            outputs.extend(
                _as_output_list(module_map[name](state.request_context))
            )
            state.executed_modules.append(f"memory:{name}")
    state.memory_outputs = outputs
    _refresh_facts(state)
    _trace(state, "memory")
    return state


def step_experts(
    state: PipelineState, components: PipelineComponents
) -> PipelineState:
    assert state.request_context is not None
    plan = state.dispatch_plan or build_dispatch_plan(
        state.context,
        mode=components.dispatch_mode,
    )
    module_map = _expert_modules(components)
    outputs: list[AgentOutput] = []
    if module_map is None:
        outputs = list(
            components.experts(
                state.request_context,
                state.perception_outputs,
            )
        )
        state.executed_modules.append("experts:legacy")
    else:
        for name in plan.expert_modules:
            outputs.extend(
                _as_output_list(
                    module_map[name](
                        state.request_context,
                        state.perception_outputs,
                        outputs,
                    )
                )
            )
            state.executed_modules.append(f"experts:{name}")
    state.expert_outputs = outputs
    _refresh_facts(state)
    _trace(state, "experts")
    return state


def step_debate(
    state: PipelineState, components: PipelineComponents
) -> PipelineState:
    assert state.request_context is not None
    state.debate_result = components.debate.run(
        _all_outputs(state),
        state.request_context,
    )
    _refresh_facts(state)
    _trace(state, "debate")
    return state


def step_critic(
    state: PipelineState, components: PipelineComponents
) -> PipelineState:
    assert state.request_context is not None
    debate = state.debate_result
    if debate is None:
        debate = DebateResult([], [], [], "low")
    refined, resolved = components.critic.run(
        state.request_context,
        _all_outputs(state),
        debate,
    )
    state.perception_outputs = [
        output for output in refined if output.layer == "感知层"
    ]
    state.memory_outputs = [
        output for output in refined if output.layer == "记忆层"
    ]
    state.expert_outputs = [
        output for output in refined if output.layer == "专家层"
    ]
    state.critic_result = resolved
    _refresh_facts(state)
    _trace(state, "critic")
    return state


def step_judge(
    state: PipelineState, components: PipelineComponents
) -> PipelineState:
    assert state.request_context is not None
    debate = state.critic_result or state.debate_result
    if debate is None:
        debate = DebateResult([], [], [], "low")
    state.judge_result = components.judge.run(
        state.request_context,
        _all_outputs(state),
        debate,
        debate_round=state.round_index,
    )
    _refresh_facts(state)
    _trace(state, "judge")
    return state


def _decision_id(state: PipelineState) -> str:
    digest = hashlib.sha256(state.query.encode("utf-8")).hexdigest()[:12]
    greenhouse = state.context.greenhouse_id if state.context else None
    return f"{greenhouse or 'unknown'}:{state.round_index}:{digest}"


def _short_circuit_decision(
    state: PipelineState,
    policy_decision: PolicyDecision,
) -> DecisionOutput:
    assert state.context is not None
    ambiguous = state.context.resolution_status == ContextResolutionStatus.AMBIGUOUS
    decision_text = (
        "温室上下文存在冲突，请先确认目标温室"
        if ambiguous
        else "缺少可确认的温室上下文，请补充温室编号"
    )
    reasons = [request.reason for request in policy_decision.evidence_requests]
    if not reasons and state.context.conflict_reason:
        reasons = [state.context.conflict_reason]
    debate = DebateResult(
        consensus=[],
        conflicts=[],
        missing_evidence=reasons,
        risk_level="low",
    )
    return DecisionOutput(
        summary=f"P0 上下文闸门短路：{decision_text}",
        decision=decision_text,
        confidence=0.0,
        risk_level="low",
        action_plan=reasons or ["请明确温室编号后重新提交"],
        debate=debate,
        traces=[],
        judge_mode="rules",
        need_human_review=True,
        reasoning_trace="；".join(reasons),
        judge_analysis={
            "policy_runtime": policy_decision.model_dump(mode="json"),
            "context_resolution": {
                "status": state.context.resolution_status.value,
                "greenhouse_id": state.context.greenhouse_id,
                "conflict_reason": state.context.conflict_reason,
            },
        },
        facts=[],
    )


def step_fetch_evidence(
    state: PipelineState,
    components: PipelineComponents,
) -> PipelineState:
    registry = _evidence_fetcher(components)
    request_by_id = {
        request.request_id: request
        for request in state.evidence_requests
    }
    outcomes = registry.fetch_all(state.evidence_requests)
    existing_ids = {fact.fact_id for fact in state.facts}
    new_facts: list[StructuredFact] = []

    for outcome in outcomes:
        if not outcome.executed or not outcome.facts:
            continue
        new_for_outcome = [
            fact
            for fact in outcome.facts
            if fact.fact_id not in existing_ids
        ]
        if not new_for_outcome:
            continue
        request = request_by_id.get(outcome.request_id)
        if request is not None and request.fact_code is not None:
            for fact in state.facts:
                if (
                    fact.code == request.fact_code
                    and fact.subject == request.subject
                ):
                    state.superseded_fact_ids.add(fact.fact_id)
        for fact in new_for_outcome:
            existing_ids.add(fact.fact_id)
            new_facts.append(fact)

    state.evidence_fetch_log.extend(outcomes)
    state.fetched_facts.extend(new_facts)
    state.last_round_new_facts = len(new_facts)
    state.round_index += 1
    _refresh_facts(state)
    _trace(
        state,
        f"evidence_fetch:executed={sum(item.executed for item in outcomes)}"
        f":new_facts={len(new_facts)}:round={state.round_index}",
    )
    return state


def step_policy_gate(
    state: PipelineState, components: PipelineComponents
) -> PipelineState:
    assert state.context is not None
    decision = state.judge_result
    fact_groups: list[list[StructuredFact]] = [list(state.facts)]
    if decision is not None:
        if components.planner is not None:
            state.execution_plan = components.planner.plan(decision)
            fact_groups.append(list(state.execution_plan.facts))
    policy_decision = components.policy_engine.evaluate(
        decision_id=_decision_id(state),
        context=state.context,
        fact_view=FactView.combine(*fact_groups),
    )
    state.policy_decision = policy_decision
    state.evidence_requests = list(policy_decision.evidence_requests)
    if decision is None:
        state.judge_result = _short_circuit_decision(state, policy_decision)
    else:
        decision.judge_analysis["policy_runtime"] = policy_decision.model_dump(
            mode="json"
        )
    _refresh_facts(state)
    _trace(state, f"policy_gate:{policy_decision.verdict.value}")
    return state


def run_canonical_sequential(
    state: PipelineState,
    components: PipelineComponents,
) -> PipelineState:
    """Run the single canonical stage order without a graph framework."""

    state = step_intake(state, components)
    if not is_context_resolved(state):
        return step_policy_gate(state, components)
    state = step_perception(state, components)
    state = step_memory(state, components)
    state = step_experts(state, components)
    state = step_debate(state, components)
    state = step_critic(state, components)
    state = step_judge(state, components)
    state = step_policy_gate(state, components)
    if should_fetch_evidence(state, components):
        state = step_fetch_evidence(state, components)
        if should_trigger_rebuttal(state, components):
            state = step_experts(state, components)
            state = step_debate(state, components)
            state = step_critic(state, components)
            state = step_judge(state, components)
        state = step_policy_gate(state, components)
    return state


__all__ = [
    "PipelineComponents",
    "PipelineState",
    "is_context_resolved",
    "request_context_from_resolved",
    "resolve_context",
    "resolve_intents",
    "run_canonical_sequential",
    "should_fetch_evidence",
    "should_trigger_rebuttal",
    "step_critic",
    "step_debate",
    "step_experts",
    "step_fetch_evidence",
    "step_intake",
    "step_judge",
    "step_memory",
    "step_perception",
    "step_policy_gate",
]
