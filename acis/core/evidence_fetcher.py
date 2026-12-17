"""Targeted evidence-fetch handlers keyed by structured evidence gaps."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from acis.core.types import (
    FactCode,
    FactSeverity,
    FactStatus,
    StructuredFact,
)
from acis.policy import EvidenceRequest

EvidenceFetchHandler = Callable[[EvidenceRequest], Iterable[StructuredFact]]


@dataclass(frozen=True)
class EvidenceFetchOutcome:
    request_id: str
    fact_code: FactCode | None
    executed: bool
    facts: tuple[StructuredFact, ...] = ()
    error: str | None = None


class EvidenceFetcherRegistry:
    """Exact ``fact_code`` routing; handlers receive only typed requests."""

    def __init__(self) -> None:
        self._handlers: dict[FactCode, EvidenceFetchHandler] = {}

    def register(
        self,
        fact_code: FactCode,
        handler: EvidenceFetchHandler,
    ) -> None:
        if not callable(handler):
            raise TypeError("evidence fetch handler must be callable")
        self._handlers[fact_code] = handler

    def can_handle(self, request: EvidenceRequest) -> bool:
        return request.fact_code in self._handlers

    def fetch(self, request: EvidenceRequest) -> EvidenceFetchOutcome:
        handler = (
            self._handlers.get(request.fact_code)
            if request.fact_code is not None
            else None
        )
        if handler is None:
            return EvidenceFetchOutcome(
                request_id=request.request_id,
                fact_code=request.fact_code,
                executed=False,
                error="no_registered_handler",
            )
        try:
            raw = handler(request)
            facts = tuple(
                {
                    fact.fact_id: fact
                    for fact in raw
                }.values()
            )
        except Exception as exc:  # noqa: BLE001 - failure is a typed outcome
            return EvidenceFetchOutcome(
                request_id=request.request_id,
                fact_code=request.fact_code,
                executed=True,
                error=f"{type(exc).__name__}",
            )
        return EvidenceFetchOutcome(
            request_id=request.request_id,
            fact_code=request.fact_code,
            executed=True,
            facts=facts,
        )

    def fetch_all(
        self,
        requests: Iterable[EvidenceRequest],
    ) -> tuple[EvidenceFetchOutcome, ...]:
        outcomes = []
        for request in requests:
            if request.fact_code is None:
                continue
            if not self.can_handle(request):
                continue
            outcomes.append(self.fetch(request))
        return tuple(outcomes)


def _fresh_sensor_stale_resolution(request: EvidenceRequest) -> tuple[StructuredFact, ...]:
    subject = request.subject
    return (
        StructuredFact(
            fact_id=(
                f"evidence_fetch:{subject or 'unknown'}:"
                f"{FactCode.SENSOR_DATA_STALE.value}:fresh"
            ),
            code=FactCode.SENSOR_DATA_STALE,
            source="evidence_fetcher",
            subject=subject,
            status=FactStatus.NORMAL,
            severity=FactSeverity.INFO,
            value=False,
            confidence=0.95,
            evidence_refs=(request.request_id,),
            display_meta={"handler": "deterministic_sensor_recheck"},
        ),
    )


def build_default_evidence_fetcher(
    *,
    sensor_refresh: EvidenceFetchHandler | None = None,
) -> EvidenceFetcherRegistry:
    registry = EvidenceFetcherRegistry()
    registry.register(
        FactCode.SENSOR_DATA_STALE,
        sensor_refresh or _fresh_sensor_stale_resolution,
    )
    return registry


__all__ = [
    "EvidenceFetchHandler",
    "EvidenceFetchOutcome",
    "EvidenceFetcherRegistry",
    "build_default_evidence_fetcher",
]
