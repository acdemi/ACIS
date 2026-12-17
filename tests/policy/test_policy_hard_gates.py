from __future__ import annotations

from acis.core.facts import FactView
from acis.core.orchestrator import AgentOrchestrator
from acis.core.types import (
    ActionCode,
    FactCode,
    FactSeverity,
    FactStatus,
    StructuredFact,
)
from acis.policy import (
    ContextResolutionStatus,
    PolicyDecision,
    PolicyEngine,
    PolicyVerdict,
    PolicyViolationError,
    ResolvedContext,
    ToolRequest,
)
from acis.reasoning.tool_router.executor import ToolExecutor, ToolRegistry


def _context(status=ContextResolutionStatus.RESOLVED, greenhouse_id="gh-a"):
    return ResolvedContext(
        greenhouse_id=greenhouse_id,
        resolution_status=status,
        crop_id="tomato",
        intents=("diagnose",),
    )


def _fact(
    code: FactCode,
    *,
    status: FactStatus,
    action: ActionCode | None = None,
    severity: FactSeverity = FactSeverity.INFO,
    confidence: float = 0.9,
) -> StructuredFact:
    return StructuredFact(
        fact_id=f"test:{code.value}:{action.value if action else 'none'}",
        code=code,
        source="test",
        subject="gh-a",
        status=status,
        severity=severity,
        recommended_action=action,
        confidence=confidence,
    )


def _action(code: ActionCode) -> StructuredFact:
    return _fact(
        FactCode.ACTION_RECOMMENDED,
        status=FactStatus.CONFIRMED,
        action=code,
    )


def test_human_review_and_spray_require_approval():
    view = FactView(
        [
            _fact(
                FactCode.PATHOLOGY_PRIMARY_DIAGNOSIS,
                status=FactStatus.CONFIRMED,
            ),
            _action(ActionCode.SPRAY),
            _fact(
                FactCode.HUMAN_REVIEW_REQUIRED,
                status=FactStatus.CONFIRMED,
            ),
        ]
    )

    decision = PolicyEngine().evaluate(
        decision_id="d-review", context=_context(), fact_view=view
    )

    assert decision.verdict == PolicyVerdict.REQUIRE_APPROVAL
    assert decision.approved_requests == ()
    assert decision.pending_proposals
    assert decision.review_ticket is not None


def test_unresolved_debate_conflict_intercepts_irrigation():
    view = FactView(
        [
            _action(ActionCode.IRRIGATION),
            _fact(
                FactCode.SOIL_MOISTURE_LOW,
                status=FactStatus.ABNORMAL,
                severity=FactSeverity.WARNING,
            ),
            _fact(
                FactCode.DEBATE_CONFLICT_DETECTED,
                status=FactStatus.CONFLICT,
                    severity=FactSeverity.WARNING,
            ),
        ]
    )

    decision = PolicyEngine().evaluate(
        decision_id="d-conflict", context=_context(), fact_view=view
    )

    assert decision.verdict == PolicyVerdict.REQUIRE_APPROVAL
    assert decision.approved_requests == ()
    assert [item.action_code for item in decision.pending_proposals] == [
        ActionCode.IRRIGATION
    ]


def test_ecology_hard_prohibition_blocks_without_pending_proposals():
    view = FactView(
        [
            _action(ActionCode.SPRAY),
            _fact(
                FactCode.ECOLOGY_SPRAY_RESTRICTED,
                status=FactStatus.ABNORMAL,
                severity=FactSeverity.CRITICAL,
            ),
        ]
    )

    decision = PolicyEngine().evaluate(
        decision_id="d-block", context=_context(), fact_view=view
    )

    assert decision.verdict == PolicyVerdict.BLOCK
    assert decision.approved_requests == ()
    assert decision.pending_proposals == ()


def test_unknown_or_ambiguous_context_is_need_evidence():
    for status in (
        ContextResolutionStatus.UNKNOWN,
        ContextResolutionStatus.AMBIGUOUS,
    ):
        resolved = ResolvedContext(
            greenhouse_id="gh-a" if status == ContextResolutionStatus.AMBIGUOUS else None,
            resolution_status=status,
            conflict_reason="温室冲突",
        )
        decision = PolicyEngine().evaluate(
            decision_id=f"d-{status.value}",
            context=resolved,
            fact_view=FactView([_action(ActionCode.IRRIGATION)]),
        )

        assert decision.verdict == PolicyVerdict.NEED_EVIDENCE
        assert decision.approved_requests == ()
        assert decision.evidence_requests


def test_stale_soil_observation_forbids_irrigation():
    view = FactView(
        [
            _action(ActionCode.IRRIGATION),
            _fact(
                FactCode.SOIL_MOISTURE_LOW,
                status=FactStatus.ABNORMAL,
                severity=FactSeverity.WARNING,
            ),
            _fact(
                FactCode.SENSOR_DATA_STALE,
                status=FactStatus.ABNORMAL,
                severity=FactSeverity.WARNING,
            ),
        ]
    )

    decision = PolicyEngine().evaluate(
        decision_id="d-stale", context=_context(), fact_view=view
    )

    assert decision.verdict == PolicyVerdict.NEED_EVIDENCE
    assert decision.approved_requests == ()
    assert any(
        request.kind == "freshness" for request in decision.evidence_requests
    )


def test_executor_rejects_non_allow_without_calling_handlers():
    calls: list[str] = []
    registry = ToolRegistry()
    registry.register("sensor_verify", lambda request: calls.append(request.tool_name) or {})
    executor = ToolExecutor(registry, dry_run=False)
    blocked = PolicyDecision(
        decision_id="d-denied",
        verdict=PolicyVerdict.REQUIRE_APPROVAL,
    )

    try:
        executor.execute(blocked)
    except PolicyViolationError:
        pass
    else:
        raise AssertionError("non-ALLOW policy decision must not execute")
    assert calls == []


def test_executor_fail_fast_stops_after_first_failure():
    calls: list[str] = []

    def fail(request: ToolRequest):
        calls.append(request.tool_name)
        raise RuntimeError("device offline")

    def should_not_run(request: ToolRequest):
        calls.append(request.tool_name)
        return {"ok": True}

    registry = ToolRegistry()
    registry.register("sensor_verify", fail)
    registry.register("image_capture", should_not_run)
    executor = ToolExecutor(registry, dry_run=False)
    allowed = PolicyDecision(
        decision_id="d-allow",
        verdict=PolicyVerdict.ALLOW,
        approved_requests=(
            ToolRequest(
                request_id="1",
                tool_name="sensor_verify",
                action_code=ActionCode.SENSOR_CHECK,
            ),
            ToolRequest(
                request_id="2",
                tool_name="image_capture",
                action_code=ActionCode.SAMPLE_COLLECTION,
            ),
        ),
    )

    results = executor.execute(allowed)

    assert [result.status for result in results] == ["failed"]
    assert calls == ["sensor_verify"]


def test_planner_route_uses_policy_decision_in_orchestrator(monkeypatch):
    monkeypatch.setenv("ACIS_ENABLE_PLANNER", "true")
    monkeypatch.setenv("AGRI_AI_PERSIST", "0")
    monkeypatch.setenv("AGRI_AI_KG_BACKEND", "memory")
    monkeypatch.setenv("AGRI_AI_RAG_BACKEND", "memory")
    orchestrator = AgentOrchestrator(use_langgraph=False)

    decision = orchestrator.run(
        "温室A番茄叶片出现黄斑，叶背有灰色霉层，如何处理？"
    )

    assert orchestrator.last_policy_decision is not None
    assert orchestrator.last_policy_decision.verdict in {
        PolicyVerdict.ALLOW,
        PolicyVerdict.REQUIRE_APPROVAL,
        PolicyVerdict.NEED_EVIDENCE,
        PolicyVerdict.NO_ACTION,
    }
    assert decision.judge_analysis["policy_runtime"]["verdict"] == (
        orchestrator.last_policy_decision.verdict.value
    )
