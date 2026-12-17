"""Stateless deterministic action policy evaluation (P0 through P5)."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from acis.core.facts import FactView
from acis.core.types import ActionCode, FactCode, FactSeverity, FactStatus, StructuredFact
from acis.policy.catalog import DEFAULT_POLICY_RULES, DEFAULT_TOOL_CATALOG
from acis.policy.models import (
    ActionPolicyRule,
    ContextResolutionStatus,
    EvidenceRequest,
    HumanReviewTicket,
    PolicyDecision,
    PolicyTraceItem,
    PolicyVerdict,
    ResolvedContext,
    ToolRequest,
    ToolSpec,
)


class PolicyEngine:
    """Evaluate an already-structured decision without side effects."""

    def __init__(
        self,
        *,
        tool_catalog: Mapping[ActionCode, ToolSpec] | None = None,
        rules: Iterable[ActionPolicyRule] | None = None,
    ) -> None:
        self.tool_catalog = dict(DEFAULT_TOOL_CATALOG)
        if tool_catalog:
            self.tool_catalog.update(tool_catalog)
        self.rules = tuple(DEFAULT_POLICY_RULES if rules is None else rules)

    def evaluate(
        self,
        *,
        decision_id: str,
        context: ResolvedContext,
        fact_view: FactView,
    ) -> PolicyDecision:
        trail: list[PolicyTraceItem] = []

        # P0: entity/context resolution is mandatory before any action lookup.
        if context.resolution_status != ContextResolutionStatus.RESOLVED:
            status = context.resolution_status.value
            reason = context.conflict_reason or f"温室上下文{status}"
            evidence = (
                EvidenceRequest(
                    request_id=f"{decision_id}:context",
                    kind="context",
                    reason=reason,
                    subject=context.greenhouse_id,
                ),
            )
            trail.append(PolicyTraceItem(gate="P0", verdict=PolicyVerdict.NEED_EVIDENCE, reason=reason))
            return PolicyDecision(
                decision_id=decision_id,
                verdict=PolicyVerdict.NEED_EVIDENCE,
                evidence_requests=evidence,
                audit_trail=tuple(trail),
            )
        trail.append(PolicyTraceItem(gate="P0", verdict=None, reason="上下文已解析"))

        action_facts = self._action_facts(fact_view)
        actions = tuple(
            dict.fromkeys(
                fact.recommended_action
                for fact in action_facts
                if fact.recommended_action not in {None, ActionCode.NONE}
            )
        )
        critical_facts = fact_view.filter(severity=FactSeverity.CRITICAL)

        # P1: no action is an explicit outcome, except for unowned critical risk.
        if not actions:
            if critical_facts:
                reasons = ("存在高危事实但尚未形成受控行动建议",)
                trail.append(
                    PolicyTraceItem(
                        gate="P1",
                        verdict=PolicyVerdict.REQUIRE_APPROVAL,
                        reason=reasons[0],
                    )
                )
                return PolicyDecision(
                    decision_id=decision_id,
                    verdict=PolicyVerdict.REQUIRE_APPROVAL,
                    review_ticket=HumanReviewTicket(
                        ticket_id=f"{decision_id}:review",
                        decision_id=decision_id,
                        reasons=reasons,
                    ),
                    audit_trail=tuple(trail),
                )
            trail.append(
                PolicyTraceItem(
                    gate="P1",
                    verdict=PolicyVerdict.NO_ACTION,
                    reason="没有需要执行的结构化动作",
                )
            )
            return PolicyDecision(
                decision_id=decision_id,
                verdict=PolicyVerdict.NO_ACTION,
                audit_trail=tuple(trail),
            )
        trail.append(PolicyTraceItem(gate="P1", verdict=None, reason="存在候选动作"))

        # P2: unknown tools and hard prohibitions block the entire proposal set.
        for action in actions:
            if action not in self.tool_catalog:
                return self._block(
                    decision_id,
                    trail,
                    f"动作 {action.value} 不在工具白名单中",
                )
            blocked_rules = [
                rule
                for rule in self.rules
                if rule.target_action == action
                and rule.effect == "block"
                and self._rule_matches(rule, context, fact_view)
            ]
            if blocked_rules:
                return self._block(
                    decision_id,
                    trail,
                    "；".join(rule.reason for rule in blocked_rules),
                    tuple(rule.policy_id for rule in blocked_rules),
                )
        trail.append(PolicyTraceItem(gate="P2", verdict=None, reason="工具白名单与硬禁忌通过"))

        # P3: human review, unresolved conflicts and approval-class tools are hard gates.
        candidates = tuple(self._build_request(decision_id, action, action_facts) for action in actions)
        approval_reasons: list[str] = []
        matched_policy_ids: list[str] = []
        if fact_view.has(FactCode.HUMAN_REVIEW_REQUIRED):
            approval_reasons.append("存在 HUMAN_REVIEW_REQUIRED 事实")

        unresolved_conflicts = self._unresolved_conflicts(fact_view)
        if unresolved_conflicts:
            approval_reasons.append(
                "存在未解决的 Debate 冲突：" + "、".join(sorted(unresolved_conflicts))
            )

        for action in actions:
            matched_rules = [
                rule
                for rule in self.rules
                if rule.target_action == action
                and rule.effect != "block"
                and self._rule_matches(rule, context, fact_view)
            ]
            effects = {rule.effect for rule in matched_rules}
            matched_policy_ids.extend(rule.policy_id for rule in matched_rules)
            if len(effects) > 1:
                approval_reasons.append(f"动作 {action.value} 命中相互冲突的策略结论")
            if any(rule.effect == "require_approval" for rule in matched_rules):
                approval_reasons.append(f"动作 {action.value} 命中人工审批规则")

            spec = self.tool_catalog[action]
            action_fact = next(
                fact
                for fact in action_facts
                if fact.recommended_action == action
            )
            if spec.default_requires_approval:
                approval_reasons.append(f"工具 {spec.tool_name} 默认要求人工审批")
            if self._action_confidence(action_fact, spec, fact_view) < spec.min_confidence:
                approval_reasons.append(f"工具 {spec.tool_name} 的关联证据置信度不足")

        if approval_reasons:
            reasons = tuple(dict.fromkeys(approval_reasons))
            trail.append(
                PolicyTraceItem(
                    gate="P3",
                    verdict=PolicyVerdict.REQUIRE_APPROVAL,
                    reason="；".join(reasons),
                    matched_rules=tuple(dict.fromkeys(matched_policy_ids)),
                )
            )
            return PolicyDecision(
                decision_id=decision_id,
                verdict=PolicyVerdict.REQUIRE_APPROVAL,
                pending_proposals=candidates,
                review_ticket=HumanReviewTicket(
                    ticket_id=f"{decision_id}:review",
                    decision_id=decision_id,
                    reasons=reasons,
                ),
                audit_trail=tuple(trail),
            )
        trail.append(PolicyTraceItem(gate="P3", verdict=None, reason="无需强制人工审批"))

        # P4: required facts and freshness must be present for every candidate.
        evidence_requests: list[EvidenceRequest] = []
        for action in actions:
            spec = self.tool_catalog[action]
            for code in spec.required_facts:
                if not self._fact_available(fact_view, code):
                    evidence_requests.append(
                        EvidenceRequest(
                            request_id=f"{decision_id}:{action.value}:{code.value}",
                            kind="fact",
                            fact_code=code,
                            reason=f"动作 {action.value} 缺少必需事实 {code.value}",
                            subject=context.greenhouse_id,
                        )
                    )
            if self._freshness_blocked(spec, fact_view):
                evidence_requests.append(
                    EvidenceRequest(
                        request_id=f"{decision_id}:{action.value}:freshness",
                        kind="freshness",
                        fact_code=FactCode.SENSOR_DATA_STALE,
                        reason=f"动作 {action.value} 依赖的观测已过期或需复测",
                        subject=context.greenhouse_id,
                    )
                )
        if fact_view.has(
            FactCode.PATHOLOGY_EVIDENCE_INSUFFICIENT,
            status=FactStatus.INSUFFICIENT,
        ):
            evidence_requests.append(
                EvidenceRequest(
                    request_id=f"{decision_id}:pathology",
                    kind="fact",
                    fact_code=FactCode.PATHOLOGY_EVIDENCE_INSUFFICIENT,
                    reason="病理证据不足，不能执行候选行动",
                    subject=context.greenhouse_id,
                )
            )
        if fact_view.has(FactCode.DEBATE_EVIDENCE_GAP, status=FactStatus.INSUFFICIENT):
            evidence_requests.append(
                EvidenceRequest(
                    request_id=f"{decision_id}:debate-gap",
                    kind="fact",
                    fact_code=FactCode.DEBATE_EVIDENCE_GAP,
                    reason="Debate 仍存在证据缺口",
                    subject=context.greenhouse_id,
                )
            )
        if evidence_requests:
            unique_requests = tuple(
                {request.request_id: request for request in evidence_requests}.values()
            )
            trail.append(
                PolicyTraceItem(
                    gate="P4",
                    verdict=PolicyVerdict.NEED_EVIDENCE,
                    reason="必需事实或数据新鲜度未满足",
                )
            )
            return PolicyDecision(
                decision_id=decision_id,
                verdict=PolicyVerdict.NEED_EVIDENCE,
                evidence_requests=unique_requests,
                audit_trail=tuple(trail),
            )
        trail.append(PolicyTraceItem(gate="P4", verdict=None, reason="证据充分且新鲜"))

        # P5: the only path that may emit approved executable requests.
        trail.append(
            PolicyTraceItem(
                gate="P5",
                verdict=PolicyVerdict.ALLOW,
                reason="全部策略门通过",
            )
        )
        return PolicyDecision(
            decision_id=decision_id,
            verdict=PolicyVerdict.ALLOW,
            approved_requests=candidates,
            audit_trail=tuple(trail),
        )

    @staticmethod
    def _action_facts(view: FactView) -> tuple[StructuredFact, ...]:
        return tuple(
            fact
            for fact in view.filter(FactCode.ACTION_RECOMMENDED)
            if fact.recommended_action is not None
        )

    @staticmethod
    def _rule_matches(
        rule: ActionPolicyRule,
        context: ResolvedContext,
        view: FactView,
    ) -> bool:
        if rule.when_all_facts and not all(
            PolicyEngine._fact_available(view, code) for code in rule.when_all_facts
        ):
            return False
        if rule.when_any_facts and not any(
            PolicyEngine._fact_available(view, code) for code in rule.when_any_facts
        ):
            return False
        if rule.forbidden_crops and context.crop_id not in rule.forbidden_crops:
            return False
        if rule.forbidden_stages and context.growth_stage not in rule.forbidden_stages:
            return False
        return True

    @staticmethod
    def _unresolved_conflicts(view: FactView) -> set[str]:
        detected = {
            str(fact.value)
            for fact in view.filter(FactCode.DEBATE_CONFLICT_DETECTED)
        }
        resolved = {
            str(fact.value)
            for fact in view.filter(FactCode.DEBATE_CONFLICT_RESOLVED)
        }
        return detected - resolved

    @staticmethod
    def _freshness_blocked(spec: ToolSpec, view: FactView) -> bool:
        if not view.has(FactCode.SENSOR_DATA_STALE, status=FactStatus.ABNORMAL):
            return False
        return any(view.has(code) for code in spec.freshness_sensitive_facts)

    @staticmethod
    def _fact_available(view: FactView, code: FactCode) -> bool:
        return any(
            fact.status not in {FactStatus.INSUFFICIENT, FactStatus.CONFLICT}
            for fact in view.filter(code)
        )

    @staticmethod
    def _action_confidence(
        action_fact: StructuredFact,
        spec: ToolSpec,
        view: FactView,
    ) -> float:
        relevant = [action_fact]
        refs = set(action_fact.evidence_refs)
        if refs:
            relevant.extend(fact for fact in view.facts if fact.fact_id in refs)
        for code in spec.required_facts:
            relevant.extend(view.filter(code))
        return min(fact.confidence for fact in relevant)

    def _build_request(
        self,
        decision_id: str,
        action: ActionCode,
        action_facts: Iterable[StructuredFact],
    ) -> ToolRequest:
        spec = self.tool_catalog[action]
        matching = [fact for fact in action_facts if fact.recommended_action == action]
        source_ids = tuple(fact.fact_id for fact in matching)
        parameters = dict(spec.parameters)
        parameters["source_fact_ids"] = list(source_ids)
        confidence = min(fact.confidence for fact in matching)
        priority: Any = (
            "high"
            if any(fact.severity == FactSeverity.CRITICAL for fact in matching)
            or confidence < 0.5
            else "medium"
        )
        return ToolRequest(
            request_id=f"{decision_id}:{action.value}",
            tool_name=spec.tool_name,
            action_code=action,
            parameters=parameters,
            priority=priority,
            timeout=spec.timeout_seconds,
            retry_max_attempts=spec.retry_max_attempts,
            retry_backoff_seconds=spec.retry_backoff_seconds,
        )

    @staticmethod
    def _block(
        decision_id: str,
        trail: list[PolicyTraceItem],
        reason: str,
        matched_rules: tuple[str, ...] = (),
    ) -> PolicyDecision:
        trail.append(
            PolicyTraceItem(
                gate="P2",
                verdict=PolicyVerdict.BLOCK,
                reason=reason,
                matched_rules=matched_rules,
            )
        )
        return PolicyDecision(
            decision_id=decision_id,
            verdict=PolicyVerdict.BLOCK,
            audit_trail=tuple(trail),
        )


__all__ = ["PolicyEngine"]
