"""Read-only queries over structured facts.

This module deliberately never parses ``claim``, ``warnings`` or ``decision``.
Consumers use the closed vocabulary in :mod:`acis.core.types` directly.
"""
from __future__ import annotations

from collections.abc import Iterable

from acis.core.types import (
    ActionCode,
    FactCode,
    FactSeverity,
    FactStatus,
    StructuredFact,
)


class FactView:
    """Immutable, query-oriented view over a collection of facts."""

    def __init__(self, facts: Iterable[StructuredFact] = ()) -> None:
        self._facts = tuple(facts)

    @property
    def facts(self) -> tuple[StructuredFact, ...]:
        return self._facts

    def has(
        self,
        code: FactCode,
        *,
        status: FactStatus | None = None,
        source: str | None = None,
        subject: str | None = None,
    ) -> bool:
        return bool(self.filter(code, status=status, source=source, subject=subject))

    def filter(
        self,
        code: FactCode | None = None,
        *,
        status: FactStatus | None = None,
        source: str | None = None,
        subject: str | None = None,
        severity: FactSeverity | None = None,
    ) -> list[StructuredFact]:
        return [
            fact
            for fact in self._facts
            if (code is None or fact.code == code)
            and (status is None or fact.status == status)
            and (source is None or fact.source == source)
            and (subject is None or fact.subject == subject)
            and (severity is None or fact.severity == severity)
        ]

    def first(
        self,
        code: FactCode,
        *,
        status: FactStatus | None = None,
        source: str | None = None,
    ) -> StructuredFact | None:
        matches = self.filter(code, status=status, source=source)
        return matches[0] if matches else None

    def recommended_actions(self, *, source: str | None = None) -> set[ActionCode]:
        return {
            fact.recommended_action
            for fact in self._facts
            if fact.code == FactCode.ACTION_RECOMMENDED
            and fact.recommended_action is not None
            and (source is None or fact.source == source)
        }

    def source_fact_ids(self, code: FactCode | None = None) -> tuple[str, ...]:
        return tuple(
            dict.fromkeys(
                fact.fact_id
                for fact in self._facts
                if code is None or fact.code == code
            )
        )

    @staticmethod
    def combine(*groups: Iterable[StructuredFact]) -> "FactView":
        return FactView(fact for group in groups for fact in group if fact is not None)


__all__ = ["FactView"]
