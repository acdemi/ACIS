"""Strict schema for versioned controlled action knowledge."""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from acis.core.types import ActionCode, FactCode

_SEMVER = re.compile(r"^\d+\.\d+\.\d+$")


class ActionKnowledgeRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    rule_id: str = Field(min_length=1)
    version: str
    source: str = Field(min_length=1)
    target_action: ActionCode
    effect: Literal["allow", "require_approval", "block"]
    required_facts: tuple[FactCode, ...] = ()
    contraindication_facts: tuple[FactCode, ...] = ()
    approval_triggers: tuple[FactCode, ...] = ()
    forbidden_crops: tuple[str, ...] = ()
    forbidden_stages: tuple[str, ...] = ()
    reason: str = Field(min_length=1)

    @field_validator("version")
    @classmethod
    def _semantic_version(cls, value: str) -> str:
        if not _SEMVER.fullmatch(value):
            raise ValueError("version must use semantic form MAJOR.MINOR.PATCH")
        return value

    @field_validator("source", "reason")
    @classmethod
    def _non_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value.strip()

    @model_validator(mode="after")
    def _allow_rules_cannot_hide_negative_conditions(self) -> "ActionKnowledgeRecord":
        if self.effect == "allow" and (
            self.contraindication_facts or self.approval_triggers
        ):
            raise ValueError(
                "allow rules must encode restrictions as separate block/approval rules"
            )
        return self


__all__ = ["ActionKnowledgeRecord"]
