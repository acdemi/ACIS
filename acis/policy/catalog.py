"""Versioned tool catalog and action policy rules.

The catalog is intentionally data-only. Policy evaluation lives in
:mod:`acis.policy.engine`, so adding a tool never adds a second routing path.
"""
from __future__ import annotations

from acis.core.types import ActionCode, FactCode
from acis.knowledge.action_kb import ActionKnowledgeStore, default_action_knowledge_store
from acis.policy.models import ActionPolicyRule, ToolSpec

CATALOG_VERSION = "2026-12-16"

DEFAULT_TOOL_CATALOG: dict[ActionCode, ToolSpec] = {
    ActionCode.IRRIGATION: ToolSpec(
        action_code=ActionCode.IRRIGATION,
        tool_name="irrigation_control",
        risk_tier="actuation",
        required_facts=(FactCode.SOIL_MOISTURE_LOW,),
        freshness_sensitive_facts=(FactCode.SOIL_MOISTURE_LOW,),
        min_confidence=0.7,
        parameters={"action": "schedule"},
        timeout_seconds=30.0,
        retry_max_attempts=2,
        retry_backoff_seconds=2.0,
    ),
    ActionCode.DRAINAGE: ToolSpec(
        action_code=ActionCode.DRAINAGE,
        tool_name="irrigation_control",
        risk_tier="actuation",
        required_facts=(FactCode.ENV_HUMIDITY_HIGH,),
        freshness_sensitive_facts=(FactCode.ENV_HUMIDITY_HIGH,),
        min_confidence=0.7,
        parameters={"action": "drain"},
        timeout_seconds=30.0,
        retry_max_attempts=2,
        retry_backoff_seconds=2.0,
    ),
    ActionCode.SPRAY: ToolSpec(
        action_code=ActionCode.SPRAY,
        tool_name="spray_workorder",
        risk_tier="actuation",
        required_facts=(FactCode.PATHOLOGY_PRIMARY_DIAGNOSIS,),
        freshness_sensitive_facts=(FactCode.PATHOLOGY_PRIMARY_DIAGNOSIS,),
        default_requires_approval=True,
        min_confidence=0.7,
        timeout_seconds=15.0,
    ),
    ActionCode.VENTILATION: ToolSpec(
        action_code=ActionCode.VENTILATION,
        tool_name="ventilation_control",
        risk_tier="actuation",
        required_facts=(),
        default_requires_approval=True,
        min_confidence=0.7,
        parameters={"mode": "auto"},
        timeout_seconds=20.0,
    ),
    ActionCode.SENSOR_CHECK: ToolSpec(
        action_code=ActionCode.SENSOR_CHECK,
        tool_name="sensor_verify",
        risk_tier="read_only",
        required_facts=(FactCode.SENSOR_ANOMALY,),
        min_confidence=0.5,
        timeout_seconds=10.0,
        retry_max_attempts=3,
        retry_backoff_seconds=1.0,
    ),
    ActionCode.SAMPLE_COLLECTION: ToolSpec(
        action_code=ActionCode.SAMPLE_COLLECTION,
        tool_name="image_capture",
        risk_tier="read_only",
        required_facts=(FactCode.VISION_EVIDENCE_MISSING,),
        min_confidence=0.5,
        parameters={"mode": "close_up", "count": 1},
        timeout_seconds=20.0,
        retry_max_attempts=2,
        retry_backoff_seconds=1.0,
    ),
    ActionCode.HUMAN_REVIEW: ToolSpec(
        action_code=ActionCode.HUMAN_REVIEW,
        tool_name="human_review",
        risk_tier="read_only",
        min_confidence=0.0,
        timeout_seconds=300.0,
    ),
}

def compile_action_policy_rules(
    store: ActionKnowledgeStore | None = None,
) -> tuple[ActionPolicyRule, ...]:
    """Compile versioned action knowledge into the existing PolicyEngine rules."""

    source_store = store or default_action_knowledge_store()
    compiled = []
    for record in source_store.records:
        triggers = tuple(
            dict.fromkeys(
                (*record.contraindication_facts, *record.approval_triggers)
            )
        )
        compiled.append(
            ActionPolicyRule(
                policy_id=record.rule_id,
                version=record.version,
                target_action=record.target_action,
                effect=record.effect,
                when_all_facts=record.required_facts,
                when_any_facts=triggers,
                forbidden_crops=record.forbidden_crops,
                forbidden_stages=record.forbidden_stages,
                reason=record.reason,
            )
        )
    return tuple(compiled)


DEFAULT_POLICY_RULES: tuple[ActionPolicyRule, ...] = compile_action_policy_rules()

ACTION_BY_TOOL_NAME: dict[str, tuple[ActionCode, ...]] = {}
for _action, _spec in DEFAULT_TOOL_CATALOG.items():
    ACTION_BY_TOOL_NAME[_spec.tool_name] = (
        *ACTION_BY_TOOL_NAME.get(_spec.tool_name, ()),
        _action,
    )


__all__ = [
    "ACTION_BY_TOOL_NAME",
    "CATALOG_VERSION",
    "DEFAULT_POLICY_RULES",
    "DEFAULT_TOOL_CATALOG",
    "compile_action_policy_rules",
]
