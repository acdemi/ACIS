"""Deterministic intent-to-module dispatch planning."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from acis.policy import ResolvedContext

PERCEPTION_MODULES = ("vision", "sensor", "weather")
MEMORY_MODULES = ("rag", "kg", "case_memory", "outcome")
EXPERT_MODULES = (
    "pathology",
    "meteorology",
    "cultivation",
    "economy",
    "ecology",
)
_ACTUATION_SENSITIVE_INTENTS = frozenset(
    {
        "alert",
        "consult",
        "control",
        "diagnose",
        "drainage",
        "irrigate",
        "spray",
        "treatment",
        "ventilation",
    }
)


@dataclass(frozen=True)
class DispatchPlan:
    perception_modules: tuple[str, ...]
    memory_modules: tuple[str, ...]
    expert_modules: tuple[str, ...]
    reason: str

    def __post_init__(self) -> None:
        for layer, modules, allowed in (
            ("perception", self.perception_modules, PERCEPTION_MODULES),
            ("memory", self.memory_modules, MEMORY_MODULES),
            ("experts", self.expert_modules, EXPERT_MODULES),
        ):
            unknown = set(modules) - set(allowed)
            if unknown:
                raise ValueError(
                    f"unknown {layer} modules: {', '.join(sorted(unknown))}"
                )


def _ordered(values: set[str], order: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(name for name in order if name in values)


def build_dispatch_plan(
    context: ResolvedContext,
    *,
    mode: Literal["selective", "full", "baseline"] = "selective",
) -> DispatchPlan:
    """Derive a deterministic module plan from resolved intents only."""

    if mode not in {"selective", "full", "baseline"}:
        raise ValueError(f"unsupported dispatch mode: {mode}")
    intents = set(context.intents or ("consult",))
    if mode == "full":
        return DispatchPlan(
            PERCEPTION_MODULES,
            MEMORY_MODULES,
            EXPERT_MODULES,
            reason="full baseline: all perception, memory and expert modules",
        )

    safety_required = bool(intents & _ACTUATION_SENSITIVE_INTENTS)
    if mode == "baseline":
        primary = "pathology" if "diagnose" in intents else "meteorology"
        expert_set = {primary}
        if safety_required:
            expert_set.add("ecology")
        return DispatchPlan(
            ("sensor",),
            (),
            _ordered(expert_set, EXPERT_MODULES),
            reason=(
                f"baseline: primary={primary}; "
                f"safety_required={safety_required}"
            ),
        )

    perception: set[str] = {"sensor"}
    memory: set[str] = set()
    experts: set[str] = set()

    if "monitor" in intents:
        experts.add("meteorology")

    if "irrigate" in intents:
        perception.update({"sensor", "weather"})
        memory.update({"kg", "case_memory", "outcome"})
        experts.update({"meteorology", "cultivation", "ecology"})

    if "diagnose" in intents:
        perception.update(PERCEPTION_MODULES)
        memory.update(MEMORY_MODULES)
        experts.update(EXPERT_MODULES)

    if "alert" in intents:
        perception.update({"sensor", "weather"})
        memory.update({"kg", "case_memory", "outcome"})
        experts.update(
            {"pathology", "meteorology", "cultivation", "ecology"}
        )

    if "consult" in intents or not (perception | memory | experts):
        perception.update(PERCEPTION_MODULES)
        memory.update(MEMORY_MODULES)
        experts.update(EXPERT_MODULES)

    if safety_required:
        experts.add("ecology")

    return DispatchPlan(
        _ordered(perception, PERCEPTION_MODULES),
        _ordered(memory, MEMORY_MODULES),
        _ordered(experts, EXPERT_MODULES),
        reason=(
            f"selective: intents={','.join(sorted(intents))}; "
            f"safety_required={safety_required}"
        ),
    )


__all__ = [
    "DispatchPlan",
    "EXPERT_MODULES",
    "MEMORY_MODULES",
    "PERCEPTION_MODULES",
    "build_dispatch_plan",
]
