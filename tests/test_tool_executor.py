"""Tool Executor admission contract after PolicyEngine integration."""
from __future__ import annotations

import pytest

from acis.core.orchestrator import AgentOrchestrator, _execute_tool_requests
from acis.observability.trace.collector import TraceCollector
from acis.policy import PolicyDecision, PolicyVerdict
from acis.policy.catalog import ACTION_BY_TOOL_NAME
from acis.policy.models import ToolRequest
from acis.reasoning.tool_router.executor import (
    REASON_DRY_RUN_BLOCKED,
    REASON_EXECUTION_ERROR,
    REASON_TOOL_NOT_REGISTERED,
    ToolExecutionResult,
    ToolExecutor,
    ToolRegistry,
    build_tool_executor,
    default_registry,
)
from acis.reasoning.tool_router.types import ToolRoutingResult

DISEASE_QUERY = "温室A番茄叶片出现黄斑，叶背有灰色霉层，如何处理？"


def _request(name: str, **parameters: object) -> ToolRequest:
    return ToolRequest(
        request_id=f"req:{name}",
        tool_name=name,
        action_code=ACTION_BY_TOOL_NAME[name][0],
        parameters=dict(parameters),
    )


def _allow(*requests: ToolRequest) -> PolicyDecision:
    return PolicyDecision(
        decision_id="test-decision",
        verdict=PolicyVerdict.ALLOW,
        approved_requests=requests,
    )


def _executor(**handlers: object) -> ToolExecutor:
    registry = ToolRegistry()
    for name, handler in handlers.items():
        registry.register(name, handler)
    return ToolExecutor(registry, dry_run=False)


def _execute_one(executor: ToolExecutor, request: ToolRequest) -> ToolExecutionResult:
    return executor.execute(_allow(request))[0]


def test_allow_executes_approved_request() -> None:
    executor = _executor(
        sensor_verify=lambda request: {"verified": True, "name": request.tool_name}
    )
    result = _execute_one(executor, _request("sensor_verify"))

    assert result.status == "executed"
    assert result.output == {"verified": True, "name": "sensor_verify"}
    assert result.fallback_reason_code is None
    assert result.duration_ms >= 0
    assert result.to_dict()["status"] == "executed"


def test_dry_run_blocks_handler_and_records_reason() -> None:
    calls: list[str] = []

    def handler(request: ToolRequest) -> dict[str, object]:
        calls.append(request.tool_name)
        return {"should": "never run"}

    executor = ToolExecutor(registry=ToolRegistry())
    executor.registry.register("sensor_verify", handler)
    result = _execute_one(executor, _request("sensor_verify"))

    assert result.status == "dry_run"
    assert result.fallback_reason_code == REASON_DRY_RUN_BLOCKED
    assert result.output is None
    assert calls == []


def test_unregistered_tool_is_skipped_with_reason() -> None:
    result = _execute_one(_executor(), _request("spray_workorder"))

    assert result.status == "skipped"
    assert result.fallback_reason_code == REASON_TOOL_NOT_REGISTERED
    assert result.output is None


def test_handler_exception_fails_fast_and_isolates_error() -> None:
    calls: list[str] = []

    def boom(request: ToolRequest) -> dict[str, object]:
        calls.append(request.tool_name)
        raise RuntimeError("device offline " + "x" * 400)

    registry = ToolRegistry()
    registry.register("sensor_verify", boom)
    registry.register("image_capture", lambda request: calls.append("second") or {})
    executor = ToolExecutor(registry, dry_run=False)

    results = executor.execute(
        _allow(_request("sensor_verify"), _request("image_capture"))
    )

    assert [result.status for result in results] == ["failed"]
    assert calls == ["sensor_verify"]
    failed = results[0]
    assert failed.fallback_reason_code == REASON_EXECUTION_ERROR
    assert failed.output is not None
    assert failed.output["error"] == "RuntimeError"
    assert failed.output["message"].startswith("device offline")
    assert len(failed.output["message"]) == 300


def test_execute_preserves_request_order() -> None:
    executor = ToolExecutor(default_registry(), dry_run=False)
    requests = (
        _request("image_capture"),
        _request("spray_workorder"),
        _request("sensor_verify"),
    )
    results = executor.execute(_allow(*requests))
    assert [result.tool_name for result in results] == [
        "image_capture",
        "spray_workorder",
        "sensor_verify",
    ]


def test_registry_rejects_invalid_registrations() -> None:
    registry = ToolRegistry()
    with pytest.raises(ValueError):
        registry.register("", lambda request: {})
    with pytest.raises(TypeError):
        registry.register("sensor_verify", "not-callable")  # type: ignore[arg-type]
    assert registry.names() == ()
    assert "sensor_verify" not in registry
    assert registry.get("sensor_verify") is None


def test_default_registry_covers_every_catalog_tool() -> None:
    registry = default_registry()
    expected = {
        "image_capture",
        "spray_workorder",
        "irrigation_control",
        "sensor_verify",
        "human_review",
        "ventilation_control",
    }
    assert set(registry.names()) == expected

    executor = ToolExecutor(registry, dry_run=False)
    by_name = {name: _request(name) for name in expected}
    for name, request in by_name.items():
        result = _execute_one(executor, request)
        assert result.status == "executed", name
        assert result.output is not None
        assert result.output["source"] == "simulated"
        assert result.output["real"] is False


def test_handlers_use_request_parameters() -> None:
    executor = ToolExecutor(default_registry(), dry_run=False)
    image = _execute_one(
        executor, _request("image_capture", count=3, mode="macro")
    )
    assert image.output is not None
    assert image.output["captured"] == 3
    assert image.output["mode"] == "macro"

    sensor = _execute_one(executor, _request("sensor_verify"))
    assert sensor.output is not None
    assert sensor.output["readings"] == {
        "temperature": 29.0,
        "humidity": 59.7,
        "soil_moisture": 43.4,
    }


def test_non_dict_handler_output_is_wrapped() -> None:
    executor = _executor(sensor_verify=lambda request: ["raw"])
    result = _execute_one(executor, _request("sensor_verify"))
    assert result.output == {"result": ["raw"]}


def test_execution_result_is_frozen_and_json_serializable() -> None:
    result = ToolExecutionResult(
        tool_name="sensor_verify", status="dry_run", duration_ms=1.23456
    )
    with pytest.raises(AttributeError):
        result.status = "executed"  # type: ignore[misc]
    assert result.to_dict() == {
        "tool_name": "sensor_verify",
        "status": "dry_run",
        "output": None,
        "fallback_reason_code": None,
        "duration_ms": 1.235,
    }


def test_build_tool_executor_is_unmounted_by_default() -> None:
    assert build_tool_executor(env={}) is None
    assert build_tool_executor(env={"ACIS_ENABLE_TOOL_EXECUTOR": "0"}) is None
    assert build_tool_executor(env={"ACIS_TOOL_EXECUTOR_LIVE": "1"}) is None


def test_build_tool_executor_defaults_to_dry_run() -> None:
    executor = build_tool_executor(env={"ACIS_ENABLE_TOOL_EXECUTOR": "true"})
    assert executor is not None
    assert executor.dry_run is True
    assert _execute_one(executor, _request("sensor_verify")).status == "dry_run"


def test_build_tool_executor_requires_explicit_live_flag() -> None:
    executor = build_tool_executor(
        env={"ACIS_ENABLE_TOOL_EXECUTOR": "1", "ACIS_TOOL_EXECUTOR_LIVE": "yes"}
    )
    assert executor is not None
    assert executor.dry_run is False
    assert _execute_one(executor, _request("sensor_verify")).status == "executed"


def test_trace_payload_adds_execution_only_when_present() -> None:
    result = ToolRoutingResult(requests=[_request("sensor_verify")])
    execution = [
        ToolExecutionResult(
            tool_name="sensor_verify", status="dry_run", duration_ms=0.5
        )
    ]
    plain = TraceCollector(trace_id="t-1").record_tool_router(result)
    with_execution = TraceCollector(trace_id="t-2").record_tool_router(
        result, execution
    )
    assert "execution" not in plain.payload
    assert with_execution.payload["execution"] == [execution[0].to_dict()]


def test_execute_policy_decision_helper_requires_allow_and_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ACIS_ENABLE_TOOL_EXECUTOR", "1")
    monkeypatch.delenv("ACIS_TOOL_EXECUTOR_LIVE", raising=False)
    assert _execute_tool_requests(None) is None
    assert _execute_tool_requests(_allow()) is None
    denied = PolicyDecision(
        decision_id="denied",
        verdict=PolicyVerdict.REQUIRE_APPROVAL,
        pending_proposals=(_request("sensor_verify"),),
    )
    assert _execute_tool_requests(denied) is None


def test_execute_policy_decision_runs_in_dry_run_when_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ACIS_ENABLE_TOOL_EXECUTOR", "1")
    monkeypatch.delenv("ACIS_TOOL_EXECUTOR_LIVE", raising=False)
    results = _execute_tool_requests(
        _allow(_request("sensor_verify"), _request("image_capture"))
    )
    assert results is not None
    assert [result.status for result in results] == ["dry_run", "dry_run"]
    assert [result.fallback_reason_code for result in results] == [
        REASON_DRY_RUN_BLOCKED
    ] * 2


def test_orchestrator_keeps_executor_unmounted_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ACIS_ENABLE_TOOL_EXECUTOR", raising=False)
    monkeypatch.delenv("ACIS_TOOL_EXECUTOR_LIVE", raising=False)
    orchestrator = AgentOrchestrator(use_langgraph=False)
    orchestrator.run(DISEASE_QUERY)
    assert orchestrator.last_tool_execution is None
    assert orchestrator.last_trace is not None


def test_env_flag_values_are_case_insensitive() -> None:
    for value in ("1", "TRUE", "Yes", " true "):
        assert build_tool_executor(env={"ACIS_ENABLE_TOOL_EXECUTOR": value}) is not None
