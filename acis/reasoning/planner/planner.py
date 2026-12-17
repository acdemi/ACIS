"""Planner MVP - turns a Judge DecisionOutput into a high-level ExecutionPlan.

Sprint 01: the Planner runs AFTER the Judge (decision-level action planning per
ADR-003), a pragmatic MVP subset of RFC-008. It is optional, enabled via
``ACIS_ENABLE_PLANNER=true``; otherwise the existing pipeline is unchanged. The
rule Planner emits policy-neutral ``ACTION_RECOMMENDED`` facts only. Tool
admission belongs to :class:`acis.policy.PolicyEngine`; the Planner never calls
tools and never maps action names to tool names.

Rule-based by default (deterministic, no API key, no new dependencies). Optional
LLM mode (``use_llm=True``) mirrors JudgeAgent/CriticEngine: DeepSeek via the
OpenAI-compatible client, JSON mode, graceful fallback to rules.
"""
from __future__ import annotations

import json
import os
from typing import Any

from acis.core.facts import FactView
from acis.core.types import (
    ActionCode,
    DecisionOutput,
    FactCode,
    FactStatus,
    StructuredFact,
)
from acis.reasoning.planner import prompts
from acis.reasoning.planner.types import ExecutionPlan

_VALID_LEVELS = {"low", "medium", "high"}

class Planner:
    """Generate an ExecutionPlan from a Judge DecisionOutput without executing tools."""

    name = "PlannerAgent"

    def __init__(self, use_llm: bool = False):
        self.use_llm = use_llm

    def plan(self, decision: DecisionOutput) -> ExecutionPlan:
        if self.use_llm:
            try:
                llm_plan = self._plan_with_llm(decision)
                if llm_plan is not None:
                    return llm_plan
            except Exception:
                pass
        return self._plan_with_rules(decision)

    # ------------------------------------------------------------------
    # rule mode
    # ------------------------------------------------------------------
    def _plan_with_rules(self, decision: DecisionOutput) -> ExecutionPlan:
        facts = self._recommend_facts(decision)
        return ExecutionPlan(
            goal=f"执行 Judge 裁决：{decision.decision}",
            steps=self._derive_steps(decision),
            required_tools=(),
            priority=self._derive_priority(decision),
            estimated_risk=self._derive_risk(decision, facts),
            estimated_cost=self._derive_cost(facts),
            facts=facts,
        )

    @staticmethod
    def _derive_steps(decision: DecisionOutput) -> list[str]:
        steps: list[str] = []
        if decision.need_human_review:
            steps.append("人工复核裁决与关键证据后再执行")
        for item in decision.action_plan[:6]:
            if item not in steps:
                steps.append(item)
        if decision.debate.missing_evidence:
            steps.append("补充缺失证据并复评")
        if not steps:
            steps.append("按裁决建议执行")
        return steps

    @classmethod
    def _recommend_facts(cls, decision: DecisionOutput) -> tuple[StructuredFact, ...]:
        all_facts = FactView.combine(
            decision.facts,
            decision.debate.facts,
            *(trace.facts for trace in decision.traces),
        )
        recommendations = list(FactView(decision.facts).filter(FactCode.ACTION_RECOMMENDED))
        sensor_anomalous = all_facts.has(
            FactCode.SENSOR_ANOMALY, status=FactStatus.ABNORMAL
        )
        if sensor_anomalous:
            anomaly = all_facts.first(
                FactCode.SENSOR_ANOMALY, status=FactStatus.ABNORMAL
            )
            recommendations.append(
                cls._action_fact(
                    decision,
                    ActionCode.SENSOR_CHECK,
                    source_fact_ids=(anomaly.fact_id,) if anomaly else (),
                )
            )
        vision_missing = all_facts.has(
            FactCode.VISION_EVIDENCE_MISSING, status=FactStatus.INSUFFICIENT
        )
        if vision_missing and not sensor_anomalous:
            missing = all_facts.first(
                FactCode.VISION_EVIDENCE_MISSING,
                status=FactStatus.INSUFFICIENT,
            )
            recommendations.append(
                cls._action_fact(
                    decision,
                    ActionCode.SAMPLE_COLLECTION,
                    source_fact_ids=(missing.fact_id,) if missing else (),
                )
            )
        pathology_confirmed = all_facts.has(
            FactCode.PATHOLOGY_PRIMARY_DIAGNOSIS, status=FactStatus.CONFIRMED
        )
        pathology_insufficient = all_facts.has(
            FactCode.PATHOLOGY_EVIDENCE_INSUFFICIENT,
            status=FactStatus.INSUFFICIENT,
        )
        if pathology_confirmed and not pathology_insufficient and not any(
            fact.recommended_action == ActionCode.SPRAY for fact in recommendations
        ):
            diagnosis = all_facts.first(
                FactCode.PATHOLOGY_PRIMARY_DIAGNOSIS, status=FactStatus.CONFIRMED
            )
            recommendations.append(
                cls._action_fact(
                    decision,
                    ActionCode.SPRAY,
                    source_fact_ids=(diagnosis.fact_id,) if diagnosis else (),
                )
            )
        return tuple(
            {
                (fact.recommended_action, fact.fact_id): fact
                for fact in recommendations
                if fact.recommended_action is not None
            }.values()
        )

    @staticmethod
    def _action_fact(
        decision: DecisionOutput,
        action: ActionCode,
        *,
        source_fact_ids: tuple[str, ...],
    ) -> StructuredFact:
        return StructuredFact(
            fact_id=f"planner:{decision.decision_id or 'pending'}:{FactCode.ACTION_RECOMMENDED.value}:{action.value}",
            code=FactCode.ACTION_RECOMMENDED,
            source="planner",
            status=FactStatus.SUSPECTED,
            recommended_action=action,
            confidence=decision.confidence,
            evidence_refs=source_fact_ids,
        )

    @staticmethod
    def _derive_priority(decision: DecisionOutput) -> str:
        if decision.need_human_review or decision.risk_level == "high":
            return "high"
        if decision.risk_level == "medium" or decision.confidence < 0.6:
            return "medium"
        return "low"

    @staticmethod
    def _derive_risk(
        decision: DecisionOutput, facts: tuple[StructuredFact, ...]
    ) -> str:
        if decision.need_human_review or decision.debate.conflicts or decision.risk_level == "high":
            return "high"
        actions = {fact.recommended_action for fact in facts}
        if ActionCode.SPRAY in actions:
            return "high"
        if decision.risk_level == "medium" or len(actions) >= 2:
            return "medium"
        return "low"

    @staticmethod
    def _derive_cost(facts: tuple[StructuredFact, ...]) -> str:
        action_set = {
            fact.recommended_action
            for fact in facts
            if fact.recommended_action is not None
        }
        if not action_set:
            return "low"
        if len(action_set) >= 3:
            return "high"
        if action_set & {ActionCode.SPRAY, ActionCode.IRRIGATION, ActionCode.DRAINAGE}:
            return "medium"
        return "low"

    # ------------------------------------------------------------------
    # llm mode
    # ------------------------------------------------------------------
    def _plan_with_llm(self, decision: DecisionOutput) -> ExecutionPlan | None:
        api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
        if not api_key:
            return None
        from openai import OpenAI

        client = OpenAI(
            api_key=api_key,
            base_url=os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
        )
        model = os.environ.get("AGRI_AI_PLANNER_MODEL") or os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": prompts.PLANNER_SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps(self._build_payload(decision), ensure_ascii=False)},
            ],
            temperature=0.1,
            response_format={"type": "json_object"},
        )
        llm = json.loads(resp.choices[0].message.content or "{}")
        fb = self._plan_with_rules(decision)
        # Model output may improve prose, but it must never select executable
        # tools. All action facts come from the deterministic rule baseline.
        return ExecutionPlan(
            goal=str(llm.get("goal") or fb.goal),
            steps=self._clean_list(llm.get("steps")) or fb.steps,
            required_tools=(),
            priority=self._clean_level(llm.get("priority"), fb.priority),
            estimated_risk=self._clean_level(llm.get("estimated_risk"), fb.estimated_risk),
            estimated_cost=self._clean_level(llm.get("estimated_cost"), fb.estimated_cost),
            facts=fb.facts,
        )

    @staticmethod
    def _build_payload(decision: DecisionOutput) -> dict[str, Any]:
        return {
            "裁决": {
                "summary": decision.summary,
                "decision": decision.decision,
                "confidence": decision.confidence,
                "risk_level": decision.risk_level,
                "need_human_review": decision.need_human_review,
                "action_plan": decision.action_plan,
                "reasoning_trace": decision.reasoning_trace,
            },
            "debate": {
                "conflicts": decision.debate.conflicts,
                "missing_evidence": decision.debate.missing_evidence,
                "risk_level": decision.debate.risk_level,
            },
            "traces": [
                {"agent": t.agent, "layer": t.layer, "claim": t.claim, "confidence": t.confidence}
                for t in decision.traces
            ],
            "output_schema": prompts.OUTPUT_SCHEMA_DESCRIPTION,
        }

    @staticmethod
    def _clean_list(value: Any) -> list[str]:
        if not isinstance(value, list):
            return []
        return [str(item).strip() for item in value if str(item).strip()]

    @staticmethod
    def _clean_level(value: Any, default: str) -> str:
        text = str(value or "").strip().lower()
        return text if text in _VALID_LEVELS else default


def build_planner() -> Planner | None:
    """Construct a Planner when ACIS_ENABLE_PLANNER is truthy, else None.

    Truthy values: ``1``, ``true``, ``yes`` (case-insensitive). Anything else
    (including unset) keeps the existing pipeline behavior unchanged.
    """
    if os.environ.get("ACIS_ENABLE_PLANNER", "").strip().lower() in {"1", "true", "yes"}:
        return Planner()
    return None
