"""Thin graph-framework adapter over :mod:`acis.core.pipeline`.

Nodes delegate directly to canonical pipeline steps. This module contains no
agent calculations, branching policy beyond ``is_context_resolved`` or retry
semantics of its own.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypedDict

from acis.core.pipeline import (
    PipelineComponents,
    PipelineState,
    is_context_resolved,
    should_fetch_evidence,
    should_trigger_rebuttal,
    step_critic,
    step_debate,
    step_experts,
    step_fetch_evidence,
    step_intake,
    step_judge,
    step_memory,
    step_perception,
    step_policy_gate,
)


class WorkflowState(TypedDict, total=False):
    query: str
    image_path: str | None
    pipeline_state: PipelineState


class AgricultureWorkflow:
    def __init__(self, orchestrator: Any):
        self.orchestrator = orchestrator

    def _components(self) -> PipelineComponents:
        return self.orchestrator._pipeline_components()

    def compile(self):
        from langgraph.graph import END, StateGraph

        graph = StateGraph(WorkflowState)
        graph.add_node("intake", self.intake_node)
        graph.add_node("perception", self.perception_node)
        graph.add_node("memory", self.memory_node)
        graph.add_node("experts", self.experts_node)
        graph.add_node("debate", self.debate_node)
        graph.add_node("critic", self.critic_node)
        graph.add_node("judge", self.judge_node)
        graph.add_node("policy_gate", self.policy_gate_node)
        graph.add_node("evidence_fetch", self.evidence_fetch_node)

        graph.set_entry_point("intake")
        graph.add_conditional_edges(
            "intake",
            self.route_after_intake,
            {
                "perception": "perception",
                "policy_gate": "policy_gate",
            },
        )
        graph.add_edge("perception", "memory")
        graph.add_edge("memory", "experts")
        graph.add_edge("experts", "debate")
        graph.add_edge("debate", "critic")
        graph.add_edge("critic", "judge")
        graph.add_edge("judge", "policy_gate")
        graph.add_conditional_edges(
            "policy_gate",
            self.route_after_policy_gate,
            {
                "evidence_fetch": "evidence_fetch",
                "end": END,
            },
        )
        graph.add_conditional_edges(
            "evidence_fetch",
            self.route_after_evidence_fetch,
            {
                "experts": "experts",
                "policy_gate": "policy_gate",
            },
        )
        return graph.compile()

    def _run_step(
        self,
        values: WorkflowState,
        step: Callable[[PipelineState, PipelineComponents], PipelineState],
    ) -> WorkflowState:
        pipeline_state = values["pipeline_state"]
        return {"pipeline_state": step(pipeline_state, self._components())}

    def intake_node(self, values: WorkflowState) -> WorkflowState:
        state = PipelineState(
            query=values["query"],
            image_path=values.get("image_path"),
        )
        return {"pipeline_state": step_intake(state, self._components())}

    @staticmethod
    def route_after_intake(values: WorkflowState) -> str:
        return "perception" if is_context_resolved(values["pipeline_state"]) else "policy_gate"

    def perception_node(self, values: WorkflowState) -> WorkflowState:
        return self._run_step(values, step_perception)

    def memory_node(self, values: WorkflowState) -> WorkflowState:
        return self._run_step(values, step_memory)

    def experts_node(self, values: WorkflowState) -> WorkflowState:
        return self._run_step(values, step_experts)

    def debate_node(self, values: WorkflowState) -> WorkflowState:
        return self._run_step(values, step_debate)

    def critic_node(self, values: WorkflowState) -> WorkflowState:
        return self._run_step(values, step_critic)

    def judge_node(self, values: WorkflowState) -> WorkflowState:
        return self._run_step(values, step_judge)

    def policy_gate_node(self, values: WorkflowState) -> WorkflowState:
        return self._run_step(values, step_policy_gate)

    def evidence_fetch_node(self, values: WorkflowState) -> WorkflowState:
        return self._run_step(values, step_fetch_evidence)

    def route_after_policy_gate(self, values: WorkflowState) -> str:
        return (
            "evidence_fetch"
            if should_fetch_evidence(
                values["pipeline_state"],
                self._components(),
            )
            else "end"
        )

    def route_after_evidence_fetch(self, values: WorkflowState) -> str:
        return (
            "experts"
            if should_trigger_rebuttal(
                values["pipeline_state"],
                self._components(),
            )
            else "policy_gate"
        )


def compile_workflow(orchestrator: Any):
    return AgricultureWorkflow(orchestrator).compile()


__all__ = ["AgricultureWorkflow", "WorkflowState", "compile_workflow"]
