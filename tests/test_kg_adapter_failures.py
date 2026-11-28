"""Neo4j failures must be logged and kept distinct from genuine empty results."""

from __future__ import annotations

import logging

import acis.knowledge.kg.adapter as adapter


class _FailingSession:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def run(self, *args, **kwargs):
        raise RuntimeError("query boom")


class _FailingDriver:
    def session(self):
        return _FailingSession()


def test_query_neo4j_logs_and_records_failure(monkeypatch, caplog):
    monkeypatch.setattr(adapter, "_get_driver", lambda: _FailingDriver())
    errors: list[str] = []

    with caplog.at_level(logging.WARNING, logger=adapter.__name__):
        rows = adapter._query_neo4j("MATCH (n) RETURN n", errors=errors)

    assert rows == []
    assert errors == ["neo4j_query_failed:RuntimeError"]
    messages = [record.getMessage() for record in caplog.records]
    assert any("neo4j query failed" in message for message in messages)
    assert any("RuntimeError" in message for message in messages)


def test_query_kg_reports_query_failure_not_empty(monkeypatch):
    monkeypatch.setattr(adapter, "_get_backend", lambda: "neo4j")
    monkeypatch.setattr(adapter, "_neo4j_available", lambda: True)

    def broken_query(cypher, params=None, errors=None):
        if errors is not None:
            errors.append("neo4j_query_failed:RuntimeError")
        return []

    monkeypatch.setattr(adapter, "_query_neo4j", broken_query)

    result = adapter.query_kg("tomato", "叶片黄斑")

    assert result["backend"] == "fallback"
    assert result["neo4j_connected"] is True
    assert result["error"] == "neo4j_query_failed:RuntimeError"
    assert "no AgriKG disease hits" not in result["error"]


def test_query_kg_reports_genuine_empty_result(monkeypatch):
    monkeypatch.setattr(adapter, "_get_backend", lambda: "neo4j")
    monkeypatch.setattr(adapter, "_neo4j_available", lambda: True)
    monkeypatch.setattr(
        adapter,
        "_query_neo4j",
        lambda cypher, params=None, errors=None: [],
    )

    result = adapter.query_kg("tomato", "叶片黄斑")

    assert result["backend"] == "fallback"
    assert result["error"] == "Neo4j reachable but no AgriKG disease hits"
