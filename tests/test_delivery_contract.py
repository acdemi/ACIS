"""Delivery contract tests for the minimal MVP (greenhouse tomato diagnosis).

Scope: the core text path, the fallback/human-review boundary, the unified
Trace export, the API data contract and the vision adapter's result parsing.
These tests intentionally do not require any external service or real LLM.
"""

from __future__ import annotations

import json

import pytest

import acis.knowledge.storage.db as storage_db
from acis.agents.judge_agent import JudgeResponseFormatError
from acis.agents.vision_agent import VisionAgent
from acis.core.orchestrator import AgentOrchestrator, _decision_payload, build_context
from acis.core.types import (
    ActionCode,
    AgentOutput,
    DebateResult,
    DecisionOutput,
    FactCode,
    FactSeverity,
    FactStatus,
    RequestContext,
    StructuredFact,
)
from acis.observability.trace import STAGE_ORDER, export_trace_json, trace_to_dict
from acis.reasoning.debate.critic import CriticEngine

QUERY = "温室A番茄叶片出现黄斑，叶背有灰色霉层，如何处理？"


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    """Every test writes its audit rows to a throw-away SQLite file."""
    monkeypatch.setattr(storage_db, "_DB_PATH", tmp_path / "delivery_test.db")
    monkeypatch.setenv("AGRI_AI_PERSIST", "1")


def _assert_decision_contract(decision, trace) -> None:
    assert isinstance(decision.decision, str) and decision.decision.strip()
    assert 0.0 <= decision.confidence <= 1.0
    assert decision.risk_level in {"low", "medium", "high"}
    assert isinstance(decision.need_human_review, bool)
    assert decision.action_plan, "action_plan must not be empty"
    assert decision.traces, "agent traces must not be empty"
    assert decision.judge_mode in {"rules", "deepseek"}
    assert decision.reasoning_trace
    assert "kg" in decision.judge_analysis
    assert trace is not None
    missing = set(STAGE_ORDER) - set(trace.stages_present)
    assert not missing, f"missing trace stages: {sorted(missing)}"


def test_rules_flow_contract():
    orchestrator = AgentOrchestrator(use_langgraph=False)
    decision = orchestrator.run(QUERY)

    _assert_decision_contract(decision, orchestrator.last_trace)
    assert decision.judge_mode == "rules"
    assert decision.decision_id is not None

    payload = trace_to_dict(orchestrator.last_trace)
    assert payload["trace_id"] == orchestrator.last_trace.trace_id
    assert payload["events"], "trace events must be serialized"
    assert all(stage in payload for stage in STAGE_ORDER)

    json_payload = json.loads(export_trace_json(orchestrator.last_trace))
    assert json_payload["trace_id"] == payload["trace_id"]


def test_langgraph_flow_contract():
    orchestrator = AgentOrchestrator(use_langgraph=True)
    decision = orchestrator.run(QUERY)

    _assert_decision_contract(decision, orchestrator.last_trace)
    assert decision.judge_mode == "rules"
    assert "request" in orchestrator.last_trace.stages_present


def test_persistence_failure_is_non_fatal(monkeypatch, caplog):
    import acis.knowledge.storage.repository as repository

    def _boom(*args, **kwargs):
        raise RuntimeError("sqlite is read-only")

    monkeypatch.setattr(repository, "save_decision", _boom)
    orchestrator = AgentOrchestrator(use_langgraph=False)
    with caplog.at_level("WARNING"):
        decision = orchestrator.run(QUERY)

    assert decision.decision
    assert decision.decision_id is None
    assert any("persistence failed" in record.getMessage() for record in caplog.records)


def test_langgraph_failure_falls_back_to_rules():
    orchestrator = AgentOrchestrator(use_langgraph=True)
    assert orchestrator._compiled_graph is not None

    class _BoomGraph:
        def invoke(self, state):  # noqa: ANN001 - test double
            raise RuntimeError("graph exploded")

    orchestrator._compiled_graph = _BoomGraph()
    decision = orchestrator.run(QUERY)

    assert decision.judge_mode == "rules"
    assert decision.decision
    assert any("回退规则编排" in item for item in decision.debate.missing_evidence)


@pytest.mark.parametrize(
    ("exc", "expected_code"),
    [
        (RuntimeError("sdk exploded"), "provider_error"),
        (JudgeResponseFormatError("response format invalid"), "response_format_error"),
    ],
)
def test_llm_judge_failure_falls_back_with_reason(monkeypatch, exc, expected_code):
    from acis.agents.judge_agent import JudgeAgent

    def _boom(*args, **kwargs):
        raise exc

    monkeypatch.setattr(JudgeAgent, "_run_llm_judge", _boom)
    orchestrator = AgentOrchestrator(use_langgraph=False, use_llm_judge=True)
    decision = orchestrator.run(QUERY)

    runtime = decision.judge_analysis["judge_runtime"]
    assert decision.judge_mode == "rules"
    assert runtime["outcome"] == "fallback"
    assert runtime["fallback_reason_code"] == expected_code
    assert runtime["retry_exhausted"] is False
    assert any("LLM Judge 不可用" in item for item in decision.debate.missing_evidence)


def test_decision_payload_exposes_trace_identity():
    orchestrator = AgentOrchestrator(use_langgraph=False)
    decision = orchestrator.run(QUERY)

    payload = _decision_payload(decision, orchestrator.last_trace)
    assert payload["decision"] == decision.decision
    assert payload["trace_id"] == orchestrator.last_trace.trace_id
    assert payload["trace_stages"] == orchestrator.last_trace.stages_present


def test_vision_agent_parses_diagnosis_block(tmp_path, monkeypatch):
    import acis.agents.vision as vision_module

    image_path = tmp_path / "tomato_leaf.jpg"
    image_path.write_bytes(b"not-a-real-image")
    monkeypatch.setattr(
        vision_module,
        "diagnose_image",
        lambda path: {
            "image_path": path,
            "diagnosis": {"primary": "番茄叶霉病", "confidence": 0.87, "top3": []},
            "note": "mock",
        },
    )
    context = RequestContext(
        query=QUERY, greenhouse_id="gh-a", crop="tomato", intent="diagnose",
        image_path=str(image_path),
    )
    output = VisionAgent().run(context)

    assert "番茄叶霉病" in output.claim
    assert output.confidence == 0.87
    assert "diagnosis" in output.evidence


def test_vision_agent_reports_visual_error(monkeypatch):
    import acis.agents.vision as vision_module

    monkeypatch.setattr(vision_module, "diagnose_image", lambda path: {"error": "模型不可用"})
    context = RequestContext(
        query=QUERY, greenhouse_id="gh-a", crop="tomato", intent="diagnose",
        image_path="missing.jpg",
    )
    output = VisionAgent().run(context)
    # A missing path is handled before model invocation; the contract stays explicit.
    assert "无法执行视觉识别" in output.claim
    assert output.confidence == 0.0


def test_critic_rule_validation_contract():
    def fact(
        code,
        *,
        status,
        severity=FactSeverity.INFO,
        action=None,
        value=None,
        source="test",
    ):
        return StructuredFact(
            fact_id=f"test:{code.value}:{action.value if action else 'none'}",
            code=code,
            source=source,
            subject="gh-a",
            status=status,
            severity=severity,
            recommended_action=action,
            value=value,
        )

    outputs = [
        AgentOutput(
            layer="感知层",
            agent="传感器Agent",
            claim="传感器读数整体正常",
            confidence=0.65,
            facts=[
                fact(
                    FactCode.ENV_HUMIDITY_HIGH,
                    status=FactStatus.ABNORMAL,
                    severity=FactSeverity.WARNING,
                    value=90.0,
                )
            ],
        ),
        AgentOutput(
            layer="专家层",
            agent="病理Agent",
            claim="病理判断首选：番茄叶霉病",
            confidence=0.85,
            facts=[
                fact(
                    FactCode.PATHOLOGY_PRIMARY_DIAGNOSIS,
                    status=FactStatus.CONFIRMED,
                    severity=FactSeverity.WARNING,
                    value="番茄叶霉病",
                )
            ],
        ),
        AgentOutput(
            layer="专家层",
            agent="气象Agent",
            claim="模拟展示文本",
            confidence=0.72,
            facts=[
                fact(
                    FactCode.ACTION_RECOMMENDED,
                    status=FactStatus.SUSPECTED,
                    action=ActionCode.IRRIGATION,
                    source="meteorology_agent",
                )
            ],
        ),
        AgentOutput(
            layer="专家层",
            agent="栽培Agent",
            claim="REDACTED",
            confidence=0.68,
            facts=[fact(FactCode.ENV_HUMIDITY_HIGH, status=FactStatus.ABNORMAL)],
        ),
    ]
    debate = DebateResult(
        consensus=[],
        conflicts=["灌溉与病害风险冲突"],
        missing_evidence=[],
        risk_level="medium",
        facts=[
            fact(
                FactCode.DEBATE_CONFLICT_DETECTED,
                status=FactStatus.CONFLICT,
                severity=FactSeverity.WARNING,
                value="irrigation_vs_high_humidity",
            )
        ],
    )
    refined, resolved = CriticEngine(use_llm=False).run(build_context(QUERY), outputs, debate)

    assert resolved.critic["triggered"] is True
    assert resolved.critic["mode"] == "rules"
    assert resolved.critic["down_weighted"], "critic must down-weight the weaker expert"
    meteorology = next(item for item in refined if item.agent == "气象Agent")
    assert meteorology.confidence < 0.72


def test_storage_roundtrip_contract():
    from acis.knowledge.storage.repository import get_decision, save_decision, set_feedback

    decision = DecisionOutput(
        summary="test",
        decision="病理判断首选：番茄叶霉病",
        confidence=0.7,
        risk_level="medium",
        action_plan=["a"],
        debate=DebateResult(consensus=[], conflicts=[], missing_evidence=[], risk_level="medium"),
        traces=[AgentOutput(layer="专家层", agent="病理Agent", claim="x", confidence=0.7)],
        judge_mode="rules",
        reasoning_trace="trace",
        judge_analysis={"kg": {"backend": "memory"}},
    )
    context = RequestContext(query=QUERY, greenhouse_id="gh-a", crop="tomato")
    decision_id = save_decision(decision, context, QUERY)
    assert decision_id > 0

    stored = get_decision(decision_id)
    assert stored["decision"] == decision.decision
    assert stored["judge_analysis"]["kg"]["backend"] == "memory"

    updated = set_feedback(decision_id, "correct", "ok")
    assert updated["feedback"] == "correct"


def test_api_diagnose_contract(monkeypatch):
    from fastapi.testclient import TestClient

    import acis.api.app as gateway_module

    fake_decision = DecisionOutput(
        summary="fake",
        decision="病理判断首选：番茄叶霉病",
        confidence=0.7,
        risk_level="medium",
        action_plan=["a"],
        debate=DebateResult(consensus=[], conflicts=[], missing_evidence=[], risk_level="medium"),
        traces=[AgentOutput(layer="专家层", agent="病理Agent", claim="x", confidence=0.7)],
        judge_mode="rules",
        reasoning_trace="trace",
        judge_analysis={"kg": {"backend": "memory"}},
        decision_id=1,
    )

    class _FakeOrchestrator:
        last_trace = None

        def __init__(self, **kwargs):
            pass

        def run(self, query, image_path=None):
            return fake_decision

    monkeypatch.setattr(gateway_module, "AgentOrchestrator", _FakeOrchestrator)
    monkeypatch.setenv("ACIS_API_KEY", "acis-test-key-0123456789abcdef0123456789")
    client = TestClient(gateway_module.app)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert isinstance(health.json()["judge_configured"], bool)

    response = client.post(
        "/diagnose",
        json={"query": QUERY},
        headers={"X-API-Key": "acis-test-key-0123456789abcdef0123456789"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["decision"] == fake_decision.decision
    assert body["judge_mode"] == "rules"
    assert body["decision_id"] == 1


@pytest.mark.parametrize(
    ("failure_point", "expected_status", "expected_detail"),
    [
        ("constructor", 500, "diagnosis failed: RuntimeError"),
        ("run", 500, "diagnosis failed: RuntimeError"),
        ("payload", 500, "diagnosis failed: RuntimeError"),
        ("value_error", 422, "invalid diagnosis input"),
    ],
)
def test_api_failure_logs_do_not_include_exception_details(
    monkeypatch, caplog, failure_point, expected_status, expected_detail
):
    from fastapi.testclient import TestClient

    import acis.api.app as gateway_module

    secret_marker = "credential=must-not-appear-in-logs"

    class _FailingOrchestrator:
        last_trace = None

        def __init__(self, **_kwargs):
            if failure_point == "constructor":
                raise RuntimeError(secret_marker)

        def run(self, _query, image_path=None):
            if failure_point == "value_error":
                raise ValueError(secret_marker)
            if failure_point == "run":
                raise RuntimeError(secret_marker)
            return DecisionOutput(
                summary="test",
                decision="test",
                confidence=0.5,
                risk_level="low",
                action_plan=["test"],
                debate=DebateResult([], [], [], "low"),
                traces=[],
            )

    monkeypatch.setattr(gateway_module, "AgentOrchestrator", _FailingOrchestrator)
    if failure_point == "payload":
        def _fail_payload(*_args, **_kwargs):
            raise RuntimeError(secret_marker)

        monkeypatch.setattr(gateway_module, "_decision_payload", _fail_payload)
    monkeypatch.setenv("ACIS_API_KEY", "acis-test-key-0123456789abcdef0123456789")
    client = TestClient(gateway_module.app, raise_server_exceptions=False)

    with caplog.at_level("ERROR", logger="acis.api.app"):
        response = client.post(
            "/diagnose",
            json={"query": QUERY},
            headers={"X-API-Key": "acis-test-key-0123456789abcdef0123456789"},
        )

    assert response.status_code == expected_status
    assert response.json()["detail"] == expected_detail
    assert secret_marker not in caplog.text


def test_api_key_comparison_rejects_non_ascii_without_raising():
    import acis.api.app as gateway_module

    assert gateway_module._api_key_matches(
        "é" * 32, "acis-test-key-0123456789abcdef0123456789"
    ) is False


def test_session_cookie_grants_local_access_without_api_key(monkeypatch):
    from fastapi.testclient import TestClient

    import acis.api.app as gateway_module

    key = "acis-test-key-0123456789abcdef0123456789"
    monkeypatch.setenv("ACIS_API_KEY", key)
    client = TestClient(gateway_module.app)

    response = client.post("/session")
    assert response.status_code == 200
    assert "acis_session" in response.cookies
    assert response.json()["expires_in"] > 0

    # The cookie is enough for protected routes; no X-API-Key header is sent.
    assert client.get("/decisions").status_code == 200


def test_session_rejects_cross_origin_and_forged_cookies(monkeypatch):
    from fastapi.testclient import TestClient

    import acis.api.app as gateway_module

    key = "acis-test-key-0123456789abcdef0123456789"
    monkeypatch.setenv("ACIS_API_KEY", key)

    cross_origin = TestClient(gateway_module.app)
    response = cross_origin.post("/session", headers={"Origin": "https://evil.example"})
    assert response.status_code == 403
    assert "acis_session" not in response.cookies

    same_origin = TestClient(gateway_module.app)
    response = same_origin.post("/session", headers={"Origin": "http://testserver"})
    assert response.status_code == 200

    forged = TestClient(gateway_module.app)
    forged.cookies.set("acis_session", "not-a-valid-token")
    assert forged.get("/decisions").status_code == 401



def test_list_decisions_exposes_web_contract_fields():
    """``GET /decisions`` must include the fields the Vue history panel renders."""
    from acis.knowledge.storage.repository import (
        list_decisions,
        save_decision,
        set_feedback,
        set_outcome,
    )

    decision = DecisionOutput(
        summary="test",
        decision="病理判断首选：番茄叶霉病",
        confidence=0.7,
        risk_level="medium",
        action_plan=["a"],
        debate=DebateResult([], [], [], "medium"),
        traces=[AgentOutput(layer="专家层", agent="病理Agent", claim="x", confidence=0.7)],
        judge_mode="rules",
        reasoning_trace="trace",
        judge_analysis={"kg": {"backend": "memory"}},
    )
    context = RequestContext(query=QUERY, greenhouse_id="gh-a", crop="tomato")
    decision_id = save_decision(decision, context, QUERY)
    set_feedback(decision_id, "partial", "复核备注")
    set_outcome(decision_id, "有效", "处置有效")

    rows = list_decisions(10)
    row = next(item for item in rows if item["id"] == decision_id)
    for field in ("query", "crop", "decision", "feedback", "feedback_note", "outcome"):
        assert field in row, f"list_decisions() is missing {field!r}"
    assert row["query"] == QUERY
    assert row["feedback"] == "partial"
    assert row["feedback_note"] == "处置有效"
    assert row["outcome"] == "有效"


def test_diagnosis_report_exposes_evidence_summary():
    """The Web '诊断依据' card reads ``report.evidence``; it must exist."""
    from acis.core.orchestrator import _decision_payload

    orchestrator = AgentOrchestrator(use_langgraph=False)
    decision = orchestrator.run(QUERY)
    payload = _decision_payload(decision, orchestrator.last_trace)

    report = payload["report"]
    assert isinstance(report.get("evidence"), list)
    assert report["evidence"], "a successful diagnosis must summarize its evidence"
    assert all(isinstance(item, str) and item.strip() for item in report["evidence"])
    # The evidence summary is persisted with report_json for history rendering.
    assert report["reasoning_trace"]

