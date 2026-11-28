"""Neo4j / KG-draft configuration must be read at call time, not import time."""

from __future__ import annotations

import acis.knowledge.kg.adapter as adapter


def test_neo4j_uri_and_user_are_read_at_call_time(monkeypatch):
    monkeypatch.setenv("NEO4J_URI", "bolt://first:7687")
    monkeypatch.setenv("NEO4J_USER", "first-user")

    assert adapter.neo4j_uri() == "bolt://first:7687"
    assert adapter.neo4j_user() == "first-user"

    monkeypatch.setenv("NEO4J_URI", "bolt://second:7687")
    monkeypatch.setenv("NEO4J_USER", "second-user")

    assert adapter.neo4j_uri() == "bolt://second:7687"
    assert adapter.neo4j_user() == "second-user"


def test_drafts_path_is_read_at_call_time(monkeypatch, tmp_path):
    first = tmp_path / "first.jsonl"
    monkeypatch.setenv("AGRI_AI_KG_DRAFTS_PATH", str(first))
    assert adapter._drafts_path() == first.resolve()

    second = tmp_path / "second.jsonl"
    monkeypatch.setenv("AGRI_AI_KG_DRAFTS_PATH", str(second))
    assert adapter._drafts_path() == second.resolve()


def test_draft_write_uses_current_path(monkeypatch, tmp_path):
    target = tmp_path / "drafts.jsonl"
    monkeypatch.setenv("AGRI_AI_KG_DRAFTS_PATH", str(target))
    monkeypatch.setenv("AGRI_AI_KG_DRAFTS_PROPOSE", "1")

    record = adapter.propose_triple("A", "causes", "B", 0.9)

    assert record is not None
    assert target.exists()
