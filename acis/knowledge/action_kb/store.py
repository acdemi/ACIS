"""Deterministic loader and exact-query backend for action knowledge."""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Protocol

import yaml

from acis.core.facts import FactView
from acis.core.types import ActionCode, FactCode, FactStatus
from acis.knowledge.action_kb.schema import ActionKnowledgeRecord

DEFAULT_RULES_PATH = Path(__file__).with_name("rules_v1.yaml")


class ActionKnowledgeBackend(Protocol):
    """Parameterized exact-match backend reserved for fixed Cypher templates."""

    def query_records(
        self,
        *,
        action_code: ActionCode,
        crop_id: str | None,
        growth_stage: str | None,
        present_fact_codes: frozenset[FactCode],
    ) -> Sequence[ActionKnowledgeRecord]: ...


class ActionKnowledgeStore:
    """Load, validate and query all applicable rules without ranking/scoring."""

    def __init__(
        self,
        records: Iterable[ActionKnowledgeRecord] = (),
        *,
        backend: ActionKnowledgeBackend | None = None,
    ) -> None:
        loaded = list(records)
        seen: set[str] = set()
        for record in loaded:
            if record.rule_id in seen:
                raise ValueError(f"duplicate rule_id: {record.rule_id}")
            if not record.version or not record.source:
                raise ValueError(f"incomplete provenance for {record.rule_id}")
            seen.add(record.rule_id)
        self._records = tuple(sorted(loaded, key=lambda item: item.rule_id))
        self._backend = backend

    @classmethod
    def from_yaml(cls, path: Path | str = DEFAULT_RULES_PATH) -> "ActionKnowledgeStore":
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or not isinstance(raw.get("rules"), list):
            raise ValueError("action knowledge YAML must contain a rules list")
        try:
            records = tuple(
                ActionKnowledgeRecord.model_validate(item)
                for item in raw["rules"]
            )
        except Exception as exc:
            raise ValueError(f"invalid action knowledge record: {exc}") from exc
        return cls(records)

    @property
    def records(self) -> tuple[ActionKnowledgeRecord, ...]:
        return self._records

    def query_applicable_rules(
        self,
        *,
        action_code: ActionCode,
        crop_id: str | None,
        growth_stage: str | None,
        fact_view: FactView,
    ) -> tuple[ActionKnowledgeRecord, ...]:
        present = frozenset(
            fact.code
            for fact in fact_view.facts
            if fact.status
            not in {FactStatus.INSUFFICIENT, FactStatus.CONFLICT}
        )
        source_records = (
            self._backend.query_records(
                action_code=action_code,
                crop_id=crop_id,
                growth_stage=growth_stage,
                present_fact_codes=present,
            )
            if self._backend is not None
            else self._records
        )
        matches = [
            record
            for record in source_records
            if record.target_action == action_code
            and (not record.forbidden_crops or crop_id not in record.forbidden_crops)
            and (
                not record.forbidden_stages
                or growth_stage not in record.forbidden_stages
            )
            and all(code in present for code in record.required_facts)
            and self._triggers_match(record, present)
        ]
        return tuple(
            sorted(
                dict.fromkeys(matches),
                key=lambda item: item.rule_id,
            )
        )

    @staticmethod
    def _triggers_match(
        record: ActionKnowledgeRecord,
        present: frozenset[FactCode],
    ) -> bool:
        triggers = (
            *record.contraindication_facts,
            *record.approval_triggers,
        )
        trigger_hit = any(code in present for code in triggers)
        if record.effect == "allow":
            return not trigger_hit
        return not triggers or trigger_hit


def default_action_knowledge_store() -> ActionKnowledgeStore:
    return ActionKnowledgeStore.from_yaml(DEFAULT_RULES_PATH)


__all__ = [
    "ActionKnowledgeBackend",
    "ActionKnowledgeStore",
    "DEFAULT_RULES_PATH",
    "default_action_knowledge_store",
]
