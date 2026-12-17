"""Tool Executor — executes only requests admitted by :class:`PolicyEngine`.

The Executor accepts a :class:`PolicyDecision`, never a Router preview or a
raw list of requests. Safety invariants:

* any verdict other than ``ALLOW`` raises ``PolicyViolationError``;
* ``dry_run=True`` — every request is short-circuited with
  ``fallback_reason_code="dry_run_blocked"``; no handler is called.
* an unregistered tool yields ``status="skipped"`` + ``tool_not_registered``
  and stops the batch;
* a handler exception yields ``status="failed"`` + ``execution_error`` and
  stops the batch (``fail_fast``), so later actions never run after a failed
  prerequisite.

Every default handler is a deterministic simulation and says so in its output
(``"source": "simulated"``); nothing here talks to real devices.
"""
from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any, Literal

from acis.policy.models import (
    PolicyDecision,
    PolicyVerdict,
    PolicyViolationError,
    ToolRequest,
)

ToolStatus = Literal["executed", "dry_run", "failed", "skipped"]
ToolHandler = Callable[[ToolRequest], Any]

#: Structured fallback reason codes (stable identifiers, safe to log/assert on).
REASON_DRY_RUN_BLOCKED = "dry_run_blocked"
REASON_TOOL_NOT_REGISTERED = "tool_not_registered"
REASON_EXECUTION_ERROR = "execution_error"

DEFAULT_HANDLERS: tuple[str, ...] = (
    "image_capture",
    "spray_workorder",
    "irrigation_control",
    "sensor_verify",
    "human_review",
    "ventilation_control",
)

_MAX_ERROR_CHARS = 300


@dataclass(frozen=True)
class ToolExecutionResult:
    """Outcome of executing one :class:`ToolRequest`.

    ``status`` is one of ``executed | dry_run | failed | skipped``;
    ``fallback_reason_code`` is ``None`` only for a real execution.
    """

    tool_name: str
    status: ToolStatus
    output: dict[str, Any] | None = None
    fallback_reason_code: str | None = None
    duration_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        """JSON-friendly payload (used by the trace `tool_router` event)."""
        return {
            "tool_name": self.tool_name,
            "status": self.status,
            "output": dict(self.output) if self.output is not None else None,
            "fallback_reason_code": self.fallback_reason_code,
            "duration_ms": round(self.duration_ms, 3),
        }


@dataclass
class ToolRegistry:
    """Name -> handler map; the executor never mutates the router registry."""

    _handlers: dict[str, ToolHandler] = field(default_factory=dict)

    def register(self, name: str, handler: ToolHandler) -> None:
        if not name or not isinstance(name, str):
            raise ValueError("tool name must be a non-empty string")
        if not callable(handler):
            raise TypeError(f"handler for {name!r} must be callable")
        self._handlers[name] = handler

    def get(self, name: str) -> ToolHandler | None:
        return self._handlers.get(name)

    def names(self) -> tuple[str, ...]:
        return tuple(self._handlers)

    def __contains__(self, name: object) -> bool:
        return name in self._handlers


class ToolExecutor:
    """Execute only policy-approved requests, stopping on the first failure."""

    def __init__(self, registry: ToolRegistry | None = None, *, dry_run: bool = True):
        self.registry = registry if registry is not None else default_registry()
        self.dry_run = dry_run

    def execute(self, decision: PolicyDecision) -> list[ToolExecutionResult]:
        if not isinstance(decision, PolicyDecision) or decision.verdict != PolicyVerdict.ALLOW:
            raise PolicyViolationError(
                "ToolExecutor requires an ALLOW PolicyDecision"
            )
        if self.dry_run:
            return [
                ToolExecutionResult(
                    tool_name=request.tool_name,
                    status="dry_run",
                    fallback_reason_code=REASON_DRY_RUN_BLOCKED,
                )
                for request in decision.approved_requests
            ]

        results: list[ToolExecutionResult] = []
        for request in decision.approved_requests:
            result = self._execute_request(request)
            results.append(result)
            if result.status != "executed":
                break
        return results

    def _execute_request(self, request: ToolRequest) -> ToolExecutionResult:
        started = perf_counter()
        handler = self.registry.get(request.tool_name)
        if handler is None:
            return ToolExecutionResult(
                tool_name=request.tool_name,
                status="skipped",
                fallback_reason_code=REASON_TOOL_NOT_REGISTERED,
                duration_ms=(perf_counter() - started) * 1000,
            )
        try:
            raw = handler(request)
        except Exception as exc:  # noqa: BLE001 - isolation boundary, reported not raised
            return ToolExecutionResult(
                tool_name=request.tool_name,
                status="failed",
                output={
                    "error": type(exc).__name__,
                    "message": str(exc)[:_MAX_ERROR_CHARS],
                },
                fallback_reason_code=REASON_EXECUTION_ERROR,
                duration_ms=(perf_counter() - started) * 1000,
            )
        output = raw if isinstance(raw, dict) else {"result": raw}
        return ToolExecutionResult(
            tool_name=request.tool_name,
            status="executed",
            output=output,
            duration_ms=(perf_counter() - started) * 1000,
        )

    def execute_all(self, decision: PolicyDecision) -> list[ToolExecutionResult]:
        """Compatibility alias for callers that used the old batch name."""
        return self.execute(decision)


def _sensor_verify_handler(request: ToolRequest) -> dict[str, Any]:
    return {
        "verified": True,
        "readings": {"temperature": 29.0, "humidity": 59.7, "soil_moisture": 43.4},
        "source": "simulated",
        "real": False,
    }


def _image_capture_handler(request: ToolRequest) -> dict[str, Any]:
    return {
        "captured": int(request.parameters.get("count", 1) or 1),
        "mode": request.parameters.get("mode", "close_up"),
        "source": "simulated",
        "real": False,
    }


def _spray_workorder_handler(request: ToolRequest) -> dict[str, Any]:
    return {
        "workorder_id": "WO-SIMULATED",
        "status": "drafted",
        "source": "simulated",
        "real": False,
    }


def _irrigation_control_handler(request: ToolRequest) -> dict[str, Any]:
    return {
        "action": request.parameters.get("action", "schedule"),
        "status": "queued",
        "source": "simulated",
        "real": False,
    }


def _human_review_handler(request: ToolRequest) -> dict[str, Any]:
    return {
        "ticket": "REVIEW-SIMULATED",
        "status": "queued",
        "source": "simulated",
        "real": False,
    }


def _ventilation_control_handler(request: ToolRequest) -> dict[str, Any]:
    return {
        "mode": request.parameters.get("mode", "auto"),
        "status": "queued",
        "source": "simulated",
        "real": False,
    }


_DEFAULT_HANDLER_MAP: dict[str, ToolHandler] = {
    "sensor_verify": _sensor_verify_handler,
    "image_capture": _image_capture_handler,
    "spray_workorder": _spray_workorder_handler,
    "irrigation_control": _irrigation_control_handler,
    "human_review": _human_review_handler,
    "ventilation_control": _ventilation_control_handler,
}


def default_registry() -> ToolRegistry:
    """Registry with the five simulated handlers, one per router descriptor."""
    registry = ToolRegistry()
    for name, handler in _DEFAULT_HANDLER_MAP.items():
        registry.register(name, handler)
    return registry


def _flag_enabled(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes"}


def build_tool_executor(
    *,
    env: Mapping[str, str] | None = None,
    registry: ToolRegistry | None = None,
) -> ToolExecutor | None:
    """Build an executor from env flags; ``None`` means "not mounted".

    ``ACIS_ENABLE_TOOL_EXECUTOR`` (default off) mounts the layer;
    ``ACIS_TOOL_EXECUTOR_LIVE=1`` is required to leave dry-run mode, so an
    accidental flag can never fire real handlers.
    """
    source = os.environ if env is None else env
    if not _flag_enabled(source.get("ACIS_ENABLE_TOOL_EXECUTOR")):
        return None
    return ToolExecutor(registry, dry_run=not _flag_enabled(source.get("ACIS_TOOL_EXECUTOR_LIVE")))


__all__ = [
    "DEFAULT_HANDLERS",
    "REASON_DRY_RUN_BLOCKED",
    "REASON_EXECUTION_ERROR",
    "REASON_TOOL_NOT_REGISTERED",
    "ToolExecutionResult",
    "ToolExecutor",
    "ToolHandler",
    "ToolRegistry",
    "ToolStatus",
    "build_tool_executor",
    "default_registry",
]
