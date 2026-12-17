from __future__ import annotations

import json

from acis.agents.judge_agent import JudgeAgent
from acis.core.facts import FactView
from acis.core.orchestrator import AgentOrchestrator
from acis.core.types import (
    ActionCode,
    AgentOutput,
    DebateResult,
    FactCode,
    FactSeverity,
    FactStatus,
    RequestContext,
    StructuredFact,
)
from acis.policy import PolicyEngine, PolicyVerdict, ResolvedContext
from acis.reasoning.debate.critic import CriticEngine
from acis.reasoning.llm_validator import (
    ConstrainedCriticOutput,
    ConstrainedJudgeOutput,
    LLMOutputRejected,
    validate_critic_output,
    validate_judge_output,
)


def _fact(code: FactCode, *, status: FactStatus, severity=FactSeverity.INFO):
    return StructuredFact(
        fact_id=f"fact:{code.value}",
        code=code,
        source="test",
        subject="gh-a",
        status=status,
        severity=severity,
        value="叶霉病" if code == FactCode.PATHOLOGY_PRIMARY_DIAGNOSIS else None,
        confidence=0.9,
    )


def test_hallucinated_hypothesis_and_illegal_action_are_rejected():
    result = validate_judge_output(
        {
            "status": "selected",
            "selected_hypothesis_id": "invented disease",
            "recommended_actions": ["drone_spray"],
            "risk_level": "high",
            "supporting_fact_ids": ["fact:pathology.primary_diagnosis"],
            "explanation": "free text cannot rescue illegal IDs",
        },
        allowed_hypothesis_ids={"叶霉病"},
        allowed_actions={ActionCode.SPRAY},
        allowed_fact_ids={"fact:pathology.primary_diagnosis"},
    )
    assert result.valid is False
    assert result.value is None
    assert result.errors


def test_hallucinated_hypothesis_with_legal_action_is_still_rejected():
    result = validate_judge_output(
        {
            "status": "selected",
            "selected_hypothesis_id": "invented disease",
            "recommended_actions": ["spray"],
            "risk_level": "high",
            "supporting_fact_ids": ["fact:pathology.primary_diagnosis"],
            "explanation": "looks plausible",
        },
        allowed_hypothesis_ids={"叶霉病"},
        allowed_actions={ActionCode.SPRAY},
        allowed_fact_ids={"fact:pathology.primary_diagnosis"},
    )
    assert result.valid is False
    assert "selected_hypothesis_id outside whitelist" in " ".join(result.errors)


def test_insufficient_cannot_recommend_action():
    result = validate_judge_output(
        {
            "status": "insufficient",
            "selected_hypothesis_id": None,
            "recommended_actions": ["spray"],
            "risk_level": "unknown",
            "supporting_fact_ids": ["fact:pathology.primary_diagnosis"],
            "explanation": "not enough evidence",
        },
        allowed_hypothesis_ids={"叶霉病"},
        allowed_actions={ActionCode.SPRAY},
        allowed_fact_ids={"fact:pathology.primary_diagnosis"},
    )
    assert result.valid is False
    assert result.value is None
    assert "non-selected judge output cannot recommend actions" in " ".join(
        result.errors
    )


def test_valid_llm_action_still_faces_policy_hard_gate():
    result = validate_judge_output(
        {
            "status": "selected",
            "selected_hypothesis_id": "叶霉病",
            "recommended_actions": ["spray"],
            "risk_level": "medium",
            "supporting_fact_ids": ["fact:pathology.primary_diagnosis"],
            "explanation": "display explanation only",
        },
        allowed_hypothesis_ids={"叶霉病"},
        allowed_actions={ActionCode.SPRAY},
        allowed_fact_ids={"fact:pathology.primary_diagnosis"},
    )
    assert result.valid is True
    output = result.value
    assert isinstance(output, ConstrainedJudgeOutput)

    base_facts = [
        _fact(
            FactCode.PATHOLOGY_PRIMARY_DIAGNOSIS,
            status=FactStatus.CONFIRMED,
            severity=FactSeverity.WARNING,
        ),
        _fact(
            FactCode.ECOLOGY_SPRAY_RESTRICTED,
            status=FactStatus.ABNORMAL,
            severity=FactSeverity.CRITICAL,
        ),
    ]
    action_facts = JudgeAgent._constrained_decision_facts(
        subject="gh-a",
        conflict_fallback=base_facts,
        output=output,
        supporting_confidence=0.8,
    )
    decision = PolicyEngine().evaluate(
        decision_id="llm-valid-spray",
        context=ResolvedContext(
            greenhouse_id="gh-a",
            resolution_status="resolved",
            crop_id="tomato",
        ),
        fact_view=FactView([*base_facts, *action_facts]),
    )
    assert decision.verdict == PolicyVerdict.BLOCK
    assert decision.approved_requests == ()
    assert decision.pending_proposals == ()


def test_invalid_judge_output_falls_back_with_human_review_fact(monkeypatch):
    def _reject(_self, *args, **kwargs):
        raise LLMOutputRejected(("selected_hypothesis_id outside whitelist",))

    monkeypatch.setattr(JudgeAgent, "_run_llm_judge", _reject)
    monkeypatch.setenv("ACIS_ENABLE_PLANNER", "0")
    monkeypatch.setenv("AGRI_AI_PERSIST", "0")
    monkeypatch.setenv("AGRI_AI_KG_BACKEND", "memory")
    monkeypatch.setenv("AGRI_AI_RAG_BACKEND", "memory")
    orchestrator = AgentOrchestrator(
        use_langgraph=False,
        use_llm_judge=True,
    )

    decision = orchestrator.run(
        "温室A番茄叶片出现黄斑，叶背有灰色霉层，如何处理？"
    )

    validation_facts = [
        fact
        for fact in decision.facts
        if fact.code == FactCode.HUMAN_REVIEW_REQUIRED
        and fact.source == "llm_validator"
    ]
    assert validation_facts
    assert orchestrator.last_policy_decision is not None
    assert orchestrator.last_policy_decision.verdict == PolicyVerdict.REQUIRE_APPROVAL


def test_constrained_critic_resolution_uses_only_whitelisted_ids():
    context_id = "gh-a"
    evidence = StructuredFact(
        fact_id="fact:humidity",
        code=FactCode.ENV_HUMIDITY_HIGH,
        source="sensor_agent",
        subject=context_id,
        status=FactStatus.ABNORMAL,
        value=90.0,
    )
    conflict = StructuredFact(
        fact_id="debate:conflict",
        code=FactCode.DEBATE_CONFLICT_DETECTED,
        source="debate_engine",
        subject=context_id,
        status=FactStatus.CONFLICT,
        value="irrigation_vs_high_humidity",
    )
    raw = json.dumps(
        {
            "status": "selected",
            "resolved_conflict_ids": ["debate:conflict"],
            "winning_fact_ids": ["fact:humidity"],
            "requires_human_review": False,
            "rationale": "展示解释",
        }
    )
    validation = validate_critic_output(
        raw,
        allowed_conflict_ids={"debate:conflict"},
        allowed_fact_ids={"fact:humidity"},
    )
    assert validation.valid is True
    output = validation.value
    assert isinstance(output, ConstrainedCriticOutput)

    output_obj = AgentOutput(
        layer="专家层",
        agent="气象Agent",
        claim="display only",
        confidence=0.7,
        facts=[evidence],
    )
    debate = DebateResult(
        consensus=[],
        conflicts=["display only"],
        missing_evidence=[],
        risk_level="medium",
        facts=[conflict],
    )
    _, resolved = CriticEngine._apply_constrained_output(
        RequestContext(
            query="hi",
            greenhouse_id=context_id,
            crop="tomato",
        ),
        [output_obj],
        debate,
        output,
        model="mock",
    )
    resolved_facts = [
        fact
        for fact in resolved.facts
        if fact.code == FactCode.DEBATE_CONFLICT_RESOLVED
    ]
    assert resolved_facts
    assert resolved_facts[0].evidence_refs == ("fact:humidity",)

    illegal = validate_critic_output(
        json.dumps(
            {
                "status": "selected",
                "resolved_conflict_ids": ["invented-conflict"],
                "winning_fact_ids": ["fact:humidity"],
                "requires_human_review": False,
                "rationale": "bad",
            }
        ),
        allowed_conflict_ids={"debate:conflict"},
        allowed_fact_ids={"fact:humidity"},
    )
    assert illegal.valid is False


def test_invalid_critic_output_is_discarded_and_requires_human_review(monkeypatch):
    conflict = StructuredFact(
        fact_id="debate:conflict",
        code=FactCode.DEBATE_CONFLICT_DETECTED,
        source="debate_engine",
        subject="gh-a",
        status=FactStatus.CONFLICT,
        value="candidate_conflict",
    )
    debate = DebateResult(
        consensus=[],
        conflicts=["display conflict"],
        missing_evidence=[],
        risk_level="medium",
        facts=[conflict],
    )

    def _reject(_self, *_args, **_kwargs):
        raise LLMOutputRejected(("winning_fact_ids outside whitelist",))

    monkeypatch.setattr(CriticEngine, "_llm_multi_round", _reject)
    context = RequestContext(query="hi", greenhouse_id="gh-a", crop="tomato")

    _, resolved = CriticEngine(use_llm=True).run(context, [], debate)

    assert resolved.critic["outcome"] == "fallback"
    assert resolved.critic["fallback_reason_code"] == "llm_validation_failed"
    assert any(
        fact.code == FactCode.HUMAN_REVIEW_REQUIRED
        and fact.source == "llm_validator"
        for fact in resolved.facts
    )
