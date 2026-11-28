"""ACIS Tool Router (Sprint 01, Phase 9) + Tool Executor (M4-1).

The Router resolves an ExecutionPlan's required_tools into ToolRequests without
executing them; the Executor (:mod:`.executor`) is the optional execution layer
(RFC-005 ``Planner -> Tool Router -> Executor``). The Executor is unmounted by
default and dry-run by default when mounted.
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
