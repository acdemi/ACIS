from __future__ import annotations

import pytest
from pydantic import ValidationError

from acis.core.facts import FactView
from acis.core.types import (
    ActionCode,
    FactCode,
    FactSeverity,
    FactStatus,
    StructuredFact,
)
from acis.knowledge.action_kb import (
    ActionKnowledgeRecord,
    ActionKnowledgeStore,
    default_action_knowledge_store,
)
from acis.policy import PolicyEngine, PolicyVerdict, ResolvedContext
from acis.policy.catalog import compile_action_policy_rules


def _fact(code: FactCode, *, action: ActionCode | None = None) -> StructuredFact:
    return StructuredFact(
        fact_id=f"fact:{code.value}:{action.value if action else 'none'}",
        code=code,
        source="test",
        subject="gh-a",
        status=FactStatus.ABNORMAL,
        severity=FactSeverity.WARNING,
        recommended_action=action,
        confidence=0.9,
    )


def test_duplicate_rule_id_is_rejected():
    record = ActionKnowledgeRecord(
        rule_id="duplicate",
        version="1.0.0",
        source="test",
        target_action=ActionCode.SPRAY,
        effect="block",
        contraindication_facts=(FactCode.ECOLOGY_SPRAY_RESTRICTED,),
        reason="test",
    )
    with pytest.raises(ValueError, match="duplicate rule_id"):
        ActionKnowledgeStore([record, record])


def test_missing_version_or_source_is_rejected_at_load(tmp_path):
    path = tmp_path / "broken.yaml"
    path.write_text(
        """
rules:
  - rule_id: broken
    source: test
    target_action: spray
    effect: block
    reason: missing version
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="invalid action knowledge record"):
        ActionKnowledgeStore.from_yaml(path)

    with pytest.raises(ValidationError):
        ActionKnowledgeRecord.model_validate(
            {
                "rule_id": "broken",
                "version": "1.0.0",
                "target_action": "spray",
                "effect": "block",
                "reason": "missing source",
            }
        )


def test_conflicting_rules_are_all_returned_and_policy_requires_approval():
    store = default_action_knowledge_store()
    facts = [
        _fact(FactCode.ACTION_RECOMMENDED, action=ActionCode.IRRIGATION),
        _fact(FactCode.SOIL_MOISTURE_LOW),
        _fact(FactCode.DEBATE_CONFLICT_DETECTED),
    ]
    view = FactView(facts)

    matches = store.query_applicable_rules(
        action_code=ActionCode.IRRIGATION,
        crop_id="tomato",
        growth_stage=None,
        fact_view=view,
    )
    matched_ids = [record.rule_id for record in matches]
    assert matched_ids == sorted(matched_ids)
    assert "kb-irrigation-deficit-allow" in matched_ids
    assert "kb-irrigation-conflict-review" in matched_ids

    policy = PolicyEngine(
        rules=compile_action_policy_rules(store),
    ).evaluate(
        decision_id="action-kb-conflict",
        context=ResolvedContext(
            greenhouse_id="gh-a",
            resolution_status="resolved",
            crop_id="tomato",
        ),
        fact_view=view,
    )
    assert policy.verdict == PolicyVerdict.REQUIRE_APPROVAL
    assert policy.approved_requests == ()
    assert policy.review_ticket is not None


def test_exact_query_is_order_independent_and_has_provenance():
    store = default_action_knowledge_store()
    facts = [
        _fact(FactCode.ACTION_RECOMMENDED, action=ActionCode.IRRIGATION),
        _fact(FactCode.SOIL_MOISTURE_LOW),
        _fact(FactCode.DEBATE_CONFLICT_DETECTED),
    ]
    forward = store.query_applicable_rules(
        action_code=ActionCode.IRRIGATION,
        crop_id="tomato",
        growth_stage="fruiting",
        fact_view=FactView(facts),
    )
    reverse = store.query_applicable_rules(
        action_code=ActionCode.IRRIGATION,
        crop_id="tomato",
        growth_stage="fruiting",
        fact_view=FactView(reversed(facts)),
    )
    assert [record.rule_id for record in forward] == [
        record.rule_id for record in reverse
    ]
    assert all(record.version and record.source for record in store.records)


def test_parameterized_backend_interface_is_exact_match_only():
    record = ActionKnowledgeRecord(
        rule_id="sensor-check",
        version="1.0.0",
        source="test",
        target_action=ActionCode.SENSOR_CHECK,
        effect="allow",
        required_facts=(FactCode.SENSOR_ANOMALY,),
        reason="exact match fixture",
    )

    class Backend:
        def __init__(self):
            self.calls = []

        def query_records(
            self,
            *,
            action_code,
            crop_id,
            growth_stage,
            present_fact_codes,
        ):
            self.calls.append(
                (
                    action_code,
                    crop_id,
                    growth_stage,
                    present_fact_codes,
                )
            )
            return [record]

    backend = Backend()
    store = ActionKnowledgeStore([record], backend=backend)
    matches = store.query_applicable_rules(
        action_code=ActionCode.SENSOR_CHECK,
        crop_id="tomato",
        growth_stage=None,
        fact_view=FactView([_fact(FactCode.SENSOR_ANOMALY)]),
    )
    assert [item.rule_id for item in matches] == ["sensor-check"]
    assert backend.calls == [
        (
            ActionCode.SENSOR_CHECK,
            "tomato",
            None,
            frozenset({FactCode.SENSOR_ANOMALY}),
        )
    ]
