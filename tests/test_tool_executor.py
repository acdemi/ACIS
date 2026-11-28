"""Tool Executor contract (M4-1).

Covers: real execution, dry-run short-circuit, unregistered-tool fallback,
handler-exception isolation, batch ordering, env-flag mounting, and the
additive trace payload.
"""
from __future__ import annotations

import pytest

from acis.core.orchestrator import AgentOrchestrator, _execute_tool_requests
from acis.observability.trace.collector import TraceCollector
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
from acis.reasoning.tool_router.types import ToolRequest, ToolRoutingResult

DISEASE_QUERY = "温室A番茄叶片出现黄斑，叶背有灰色霉层，如何处理？"


def _request(name: str, **parameters: object) -> ToolRequest:
    return ToolRequest(tool_name=name, parameters=dict(parameters))


def _executor(**handlers: object) -> ToolExecutor:
    registry = ToolRegistry()
    for name, handler in handlers.items():
        registry.register(name, handler)
    return ToolExecutor(registry, dry_run=False)


def test_execute_returns_executed_output_without_fallback_reason() -> None:
    executor = _executor(sensor_verify=lambda req: {"verified": True, "name": req.tool_name})

    result = executor.execute(_request("sensor_verify"))

    assert result.status == "executed"
    assert result.output == {"verified": True, "name": "sensor_verify"}
    assert result.fallback_reason_code is None
    assert result.duration_ms >= 0
    payload = result.to_dict()
    assert payload["status"] == "executed"
    assert payload["duration_ms"] == round(result.duration_ms, 3)


def test_dry_run_blocks_handler_and_records_reason() -> None:
    calls: list[str] = []

    def handler(request: ToolRequest) -> dict[str, object]:
        calls.append(request.tool_name)
        return {"should": "never run"}

    executor = ToolExecutor(registry=ToolRegistry())
    executor.registry.register("sensor_verify", handler)

    result = executor.execute(_request("sensor_verify"))

    assert result.status == "dry_run"
    assert result.fallback_reason_code == REASON_DRY_RUN_BLOCKED
    assert result.output is None
    assert calls == []


def test_unregistered_tool_is_skipped_with_reason() -> None:
    executor = _executor()

    result = executor.execute(_request("drone_spray"))

    assert result.status == "skipped"
    assert result.fallback_reason_code == REASON_TOOL_NOT_REGISTERED
    assert result.output is None


def test_handler_exception_is_isolated_and_batch_continues() -> None:
    def boom(request: ToolRequest) -> dict[str, object]:
        raise RuntimeError("device offline " + "x" * 400)

    executor = ToolExecutor(ToolRegistry(), dry_run=False)
    executor.registry.register("sensor_verify", boom)
    executor.registry.register("human_review", lambda req: {"ticket": "R-1"})

    results = executor.execute_all(
        [_request("human_review"), _request("sensor_verify"), _request("human_review")]
    )

    assert [r.status for r in results] == ["executed", "failed", "executed"]
    failed = results[1]
    assert failed.fallback_reason_code == REASON_EXECUTION_ERROR
    assert failed.output is not None
    assert failed.output["error"] == "RuntimeError"
    assert failed.output["message"].startswith("device offline")
    assert len(failed.output["message"]) == 300


def test_execute_all_preserves_request_order() -> None:
    executor = ToolExecutor(default_registry(), dry_run=False)

    results = executor.execute_all(
        [_request("image_capture"), _request("spray_workorder"), _request("sensor_verify")]
    )

    assert [r.tool_name for r in results] == [
        "image_capture",
        "spray_workorder",
        "sensor_verify",
    ]


def test_registry_rejects_invalid_registrations() -> None:
    registry = ToolRegistry()

    with pytest.raises(ValueError):
        registry.register("", lambda req: {})
    with pytest.raises(TypeError):
        registry.register("sensor_verify", "not-callable")  # type: ignore[arg-type]

    assert registry.names() == ()
    assert "sensor_verify" not in registry
    assert registry.get("sensor_verify") is None


def test_default_registry_covers_every_router_tool() -> None:
    registry = default_registry()
    expected = {
        "image_capture",
        "spray_workorder",
        "irrigation_control",
        "sensor_verify",
        "human_review",
    }

    assert set(registry.names()) == expected

    executor = ToolExecutor(registry, dry_run=False)
    for name in sorted(expected):
        result = executor.execute(_request(name))
        assert result.status == "executed", name
        assert result.output is not None
        assert result.output["source"] == "simulated"
        assert result.output["real"] is False


def test_sensor_handler_returns_simulated_readings() -> None:
    result = ToolExecutor(default_registry(), dry_run=False).execute(_request("sensor_verify"))

    assert result.output is not None
    readings = result.output["readings"]
    assert readings == {"temperature": 29.0, "humidity": 59.7, "soil_moisture": 43.4}


def test_image_handler_uses_request_parameters() -> None:
    result = ToolExecutor(default_registry(), dry_run=False).execute(
        _request("image_capture", count=3, mode="macro")
    )

    assert result.output is not None
    assert result.output["captured"] == 3
    assert result.output["mode"] == "macro"


def test_non_dict_handler_output_is_wrapped() -> None:
    executor = _executor(sensor_verify=lambda req: ["raw"])

    result = executor.execute(_request("sensor_verify"))

    assert result.status == "executed"
    assert result.output == {"result": ["raw"]}


def test_execution_result_is_frozen_and_json_serializable() -> None:
    result = ToolExecutionResult(tool_name="sensor_verify", status="dry_run", duration_ms=1.23456)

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
    assert executor.execute(_request("sensor_verify")).status == "dry_run"


def test_build_tool_executor_requires_explicit_live_flag() -> None:
    executor = build_tool_executor(
        env={"ACIS_ENABLE_TOOL_EXECUTOR": "1", "ACIS_TOOL_EXECUTOR_LIVE": "yes"}
    )

    assert executor is not None
    assert executor.dry_run is False
    assert executor.execute(_request("sensor_verify")).status == "executed"


def test_trace_payload_adds_execution_only_when_present() -> None:
    result = ToolRoutingResult(requests=[_request("sensor_verify")])
    execution = [ToolExecutionResult(tool_name="sensor_verify", status="dry_run", duration_ms=0.5)]

    plain = TraceCollector(trace_id="t-1").record_tool_router(result)
    with_execution = TraceCollector(trace_id="t-2").record_tool_router(result, execution)

    assert "execution" not in plain.payload
    assert plain.payload["requests"][0]["tool_name"] == "sensor_verify"
    assert with_execution.payload["execution"] == [execution[0].to_dict()]
    assert with_execution.payload["requests"] == plain.payload["requests"]


def test_execute_tool_requests_returns_none_without_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ACIS_ENABLE_TOOL_EXECUTOR", "1")

    assert _execute_tool_requests(None) is None
    assert _execute_tool_requests(ToolRoutingResult(requests=[])) is None


def test_execute_tool_requests_stays_unmounted_without_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ACIS_ENABLE_TOOL_EXECUTOR", raising=False)
    monkeypatch.delenv("ACIS_TOOL_EXECUTOR_LIVE", raising=False)

    assert _execute_tool_requests(ToolRoutingResult(requests=[_request("sensor_verify")])) is None


def test_execute_tool_requests_runs_in_dry_run_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ACIS_ENABLE_TOOL_EXECUTOR", "1")
    monkeypatch.delenv("ACIS_TOOL_EXECUTOR_LIVE", raising=False)

    results = _execute_tool_requests(
        ToolRoutingResult(requests=[_request("sensor_verify"), _request("image_capture")])
    )

    assert results is not None
    assert [r.status for r in results] == ["dry_run", "dry_run"]
    assert [r.fallback_reason_code for r in results] == [REASON_DRY_RUN_BLOCKED] * 2


def test_orchestrator_keeps_executor_unmounted_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ACIS_ENABLE_TOOL_EXECUTOR", raising=False)
    monkeypatch.delenv("ACIS_TOOL_EXECUTOR_LIVE", raising=False)

    orchestrator = AgentOrchestrator(use_langgraph=False)
    assert orchestrator.last_tool_execution is None

    orchestrator.run(DISEASE_QUERY)

    assert orchestrator.last_tool_execution is None
    assert orchestrator.last_trace is not None
    tool_router_payload = orchestrator.last_trace.by_stage("tool_router")
    assert tool_router_payload is not None
    assert "execution" not in tool_router_payload


def test_env_flag_values_are_case_insensitive() -> None:
    for value in ("1", "TRUE", "Yes", " true "):
        executor = build_tool_executor(env={"ACIS_ENABLE_TOOL_EXECUTOR": value})
        assert executor is not None, value

