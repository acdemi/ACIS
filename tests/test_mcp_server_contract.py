"""Contract tests for the two FastMCP servers (kg is the authoritative one)."""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any

import pytest

from acis.knowledge.kg import mcp_server as kg_server
from acis.knowledge.rag import knowledge_base as rag_server

AUTHORITATIVE_SERVER = "agri-knowledge-graph"
EXPERIMENTAL_SERVER = "agri-knowledge"
KG_TOOLS = {
    "search_disease",
    "get_disease_chain",
    "list_crop_diseases",
    "search_pesticide",
    "search_by_conditions",
    "get_kg_status",
    "search_entity",
    "get_entity_relations",
    "find_entity_path",
}
RAG_TOOLS = {
    "search_disease",
    "get_disease_info",
    "get_farming_guide",
    "get_optimal_conditions",
    "diagnose_and_advise",
}
SHARED_TOOL = "search_disease"
SHARED_RESOURCE = "knowledge://diseases"


def _tool_names(server: Any) -> set[str]:
    manager = getattr(server, "_tool_manager", None)
    if manager is None:
        pytest.skip("FastMCP exposes no _tool_manager in this mcp version")
    return {tool.name for tool in manager.list_tools()}


def _resource_uris(server: Any) -> set[str]:
    manager = getattr(server, "_resource_manager", None)
    if manager is None:
        pytest.skip("FastMCP exposes no _resource_manager in this mcp version")
    return {str(resource.uri) for resource in manager.list_resources()}


def test_kg_server_is_the_authoritative_one() -> None:
    assert kg_server.mcp.name == AUTHORITATIVE_SERVER


def test_rag_server_is_kept_as_the_experimental_one() -> None:
    assert rag_server.mcp.name == EXPERIMENTAL_SERVER
    assert rag_server.mcp.name != AUTHORITATIVE_SERVER


def test_kg_tool_surface_matches_the_contract() -> None:
    assert _tool_names(kg_server.mcp) == KG_TOOLS


def test_rag_tool_surface_matches_the_contract() -> None:
    assert _tool_names(rag_server.mcp) == RAG_TOOLS


def test_both_servers_expose_the_shared_resource() -> None:
    assert SHARED_RESOURCE in _resource_uris(kg_server.mcp)
    assert SHARED_RESOURCE in _resource_uris(rag_server.mcp)


def test_shared_tool_has_the_same_call_signature() -> None:
    kg_params = inspect.signature(kg_server.search_disease).parameters
    rag_params = inspect.signature(rag_server.search_disease).parameters
    assert list(kg_params) == list(rag_params)
    assert [p.default for p in kg_params.values()] == [p.default for p in rag_params.values()]


def test_kg_search_disease_falls_back_without_the_graph() -> None:
    hits = kg_server._fallback_search_disease("叶片黄斑", "番茄")
    assert isinstance(hits, list)
    assert hits, "the built-in DISEASE_DB fallback must return something for a common symptom"
    assert {"disease", "crop", "source"} <= set(hits[0])


def test_contract_document_names_the_authoritative_server() -> None:
    doc = Path(__file__).resolve().parents[1] / "docs" / "context" / "MCP_CONTRACT.md"
    text = doc.read_text(encoding="utf-8")
    assert AUTHORITATIVE_SERVER in text
    assert "唯一对外 MCP 入口" in text
    for name in (KG_TOOLS | RAG_TOOLS) - {"diagnose_and_advise"}:
        assert f"`{name}(" in text, f"{name} missing from MCP_CONTRACT.md"