"""Compatibility tool preview plus policy-gated Executor.

The Router previews legacy ``ExecutionPlan.required_tools`` from the policy
catalog for traces only. The Executor accepts solely an ``ALLOW``
``PolicyDecision`` produced by :mod:`acis.policy`; it is unmounted by default
and dry-run by default when mounted.
"""
from acis.reasoning.tool_router.executor import (
    ToolExecutionResult,
    ToolExecutor,
    ToolRegistry,
    build_tool_executor,
    default_registry,
)
from acis.reasoning.tool_router.router import ToolRouter
from acis.reasoning.tool_router.types import (
    RetryPolicy,
    ToolDescriptor,
    ToolRequest,
    ToolRoutingResult,
)

__all__ = [
    "RetryPolicy",
    "ToolDescriptor",
    "ToolExecutionResult",
    "ToolExecutor",
    "ToolRegistry",
    "ToolRequest",
    "ToolRouter",
    "ToolRoutingResult",
    "build_tool_executor",
    "default_registry",
]
