"""Compatibility preview router backed by the policy tool catalog.

This module no longer owns a second tool registry. Its output is a preview for
tracing only and is never accepted by the executor; execution requires a
``PolicyDecision`` with an ``ALLOW`` verdict.
"""
from __future__ import annotations

from typing import Any

from acis.policy.catalog import ACTION_BY_TOOL_NAME, DEFAULT_TOOL_CATALOG
from acis.reasoning.planner.types import ExecutionPlan
from acis.reasoning.tool_router.types import (
    RetryPolicy,
    ToolDescriptor,
    ToolRequest,
    ToolRoutingResult,
)


def _descriptor_from_policy(spec: Any) -> ToolDescriptor:
    return ToolDescriptor(
        name=spec.tool_name,
        description=f"policy action: {spec.action_code.value}",
        parameters=dict(spec.parameters),
        timeout_seconds=spec.timeout_seconds,
        retry_policy=RetryPolicy(
            max_attempts=spec.retry_max_attempts,
            backoff_seconds=spec.retry_backoff_seconds,
        ),
    )


def _default_registry() -> dict[str, ToolDescriptor]:
    registry: dict[str, ToolDescriptor] = {}
    for spec in DEFAULT_TOOL_CATALOG.values():
        registry.setdefault(spec.tool_name, _descriptor_from_policy(spec))
    return registry


_DEFAULT_REGISTRY = _default_registry()


class ToolRouter:
    """Resolve preview tool names using descriptors from ``policy.catalog``."""

    def __init__(self, registry: dict[str, ToolDescriptor] | None = None):
        self.registry: dict[str, ToolDescriptor] = dict(_DEFAULT_REGISTRY)
        if registry:
            self.registry.update(registry)

    def route(self, plan: ExecutionPlan) -> ToolRoutingResult:
        requests: list[ToolRequest] = []
        unresolved: list[str] = []
        for tool_name in plan.required_tools:
            descriptor = self.registry.get(tool_name)
            if descriptor is None:
                if tool_name not in unresolved:
                    unresolved.append(tool_name)
                continue
            requests.append(self._build_request(plan, descriptor))
        return ToolRoutingResult(requests=requests, unresolved=unresolved)

    @staticmethod
    def _build_request(plan: ExecutionPlan, descriptor: ToolDescriptor) -> ToolRequest:
        parameters: dict[str, Any] = dict(descriptor.parameters)
        parameters.setdefault("goal", plan.goal)
        action_code = ACTION_BY_TOOL_NAME[descriptor.name][0]
        return ToolRequest(
            request_id=f"preview:{descriptor.name}",
            tool_name=descriptor.name,
            action_code=action_code,
            parameters=parameters,
            priority=plan.priority,
            timeout=descriptor.timeout_seconds,
            retry_max_attempts=descriptor.retry_policy.max_attempts,
            retry_backoff_seconds=descriptor.retry_policy.backoff_seconds,
        )
