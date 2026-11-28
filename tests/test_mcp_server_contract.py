"""Contract tests for the single knowledge-domain MCP entry (M4-4).

After M4-4 the repository has exactly one knowledge MCP server
(`agri-knowledge-graph`); `acis/knowledge/rag/knowledge_base.py` is a plain
in-process module. `vision-perception` (`acis/agents/vision.py`) stays a
separate perception-domain server and is whitelisted here on purpose.
"""

from __future__ import annotations

import inspect
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from acis.knowledge.kg import mcp_server as kg_server
from acis.knowledge.rag import knowledge_base as rag_kb

REPO_ROOT = Path(__file__).resolve().parents[1]
AUTHORITATIVE_SERVER = "agri-knowledge-graph"
SEPARATE_DOMAIN_SERVERS = {"vision-perception"}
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
SHARED_RESOURCE = "knowledge://diseases"
_FASTMCP_RE = re.compile(r'FastMCP\(\s*"([^"]+)"')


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


def _fastmcp_names(root: Path) -> set[str]:
    names: set[str] = set()
    for path in sorted(root.rglob("*.py")):
        names.update(_FASTMCP_RE.findall(path.read_text(encoding="utf-8")))
    return names


# --------------------------------------------------------------------------
# single entry point
# --------------------------------------------------------------------------

def test_kg_server_is_the_authoritative_one() -> None:
    assert kg_server.mcp.name == AUTHORITATIVE_SERVER


def test_knowledge_package_exposes_exactly_one_mcp_server() -> None:
    assert _fastmcp_names(REPO_ROOT / "acis" / "knowledge") == {AUTHORITATIVE_SERVER}


def test_repo_mcp_inventory_is_the_documented_pair() -> None:
    inventory = _fastmcp_names(REPO_ROOT / "acis")
    assert inventory == {AUTHORITATIVE_SERVER} | SEPARATE_DOMAIN_SERVERS


def test_rag_module_exposes_no_mcp_server() -> None:
    assert not hasattr(rag_kb, "mcp")
    with pytest.raises(AttributeError, match=AUTHORITATIVE_SERVER):
        rag_kb.mcp  # noqa: B018 - attribute access is the assertion
    assert "FastMCP(" not in inspect.getsource(rag_kb)


def test_deprecated_module_entry_points_at_the_kg_server() -> None:
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    proc = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "-m", "acis.knowledge.rag.knowledge_base"],
        cwd=REPO_ROOT,
        capture_output=True,
        timeout=120,
        check=False,
        env=env,
    )
    stderr = proc.stderr.decode("utf-8", "replace")
    assert proc.returncode == 2, stderr
    assert AUTHORITATIVE_SERVER in stderr


# --------------------------------------------------------------------------
# KG surface (the only external one)
# --------------------------------------------------------------------------

def test_kg_tool_surface_matches_the_contract() -> None:
    assert _tool_names(kg_server.mcp) == KG_TOOLS


def test_kg_exposes_only_the_shared_resource() -> None:
    assert _resource_uris(kg_server.mcp) == {SHARED_RESOURCE}


def test_kg_search_disease_falls_back_without_the_graph() -> None:
    hits = kg_server._fallback_search_disease("叶片黄斑", "番茄")
    assert isinstance(hits, list)
    assert hits, "the built-in DISEASE_DB fallback must return something for a common symptom"
    assert {"disease", "crop", "source"} <= set(hits[0])


def test_contract_document_names_the_authoritative_server() -> None:
    doc = REPO_ROOT / "docs" / "context" / "MCP_CONTRACT.md"
    text = doc.read_text(encoding="utf-8")
    assert AUTHORITATIVE_SERVER in text
    assert "唯一对外 MCP 入口" in text
    for name in sorted(KG_TOOLS):
        assert f"`{name}(" in text, f"{name} missing from MCP_CONTRACT.md"
    for name in sorted(SEPARATE_DOMAIN_SERVERS):
        assert name in text, f"{name} must be documented as a separate domain server"


# --------------------------------------------------------------------------
# RAG capability kept in-process (no feature loss)
# --------------------------------------------------------------------------

def test_rag_search_disease_still_works_in_process() -> None:
    hits = rag_kb.search_disease("叶片背面有灰色霉层", "tomato")
    assert hits, "in-process retrieval must keep working after dropping the FastMCP surface"
    assert hits[0]["disease_id"] == "tomato_leaf_mold"
    assert {"disease_id", "name", "crop", "match_score", "full_info"} <= set(hits[0])


def test_rag_disease_info_and_guides_still_work_in_process() -> None:
    info = rag_kb.get_disease_info("tomato_leaf_mold")
    assert info["name"] == "番茄叶霉病"
    assert "error" in rag_kb.get_disease_info("no_such_disease")

    guide = rag_kb.get_farming_guide("tomato")
    assert guide["name"] == "番茄种植管理指南"
    assert rag_kb.get_farming_guide("番茄")["name"] == guide["name"]
    assert "error" in rag_kb.get_farming_guide("no_such_crop")

    conditions = rag_kb.get_optimal_conditions("番茄", "结果期")
    assert conditions["stage"] == "结果期"
    assert "optimal_conditions" in conditions
    assert "error" in rag_kb.get_optimal_conditions("no_such_crop")


def test_rag_diagnose_and_advise_keeps_the_combined_flow() -> None:
    result = rag_kb.diagnose_and_advise(
        "tomato", "叶片背面有灰色霉层", {"temperature": 30, "humidity": 90}
    )
    assert result["possible_diseases"]
    assert any("湿度" in issue for issue in result["environment_issues"])
    assert result["recommended_actions"]
    assert result["missing_information"] == []


def test_rag_diagnose_and_advise_requests_missing_information_without_match() -> None:
    result = rag_kb.diagnose_and_advise("tomato", "植株整体发亮")
    assert result["possible_diseases"] == []
    assert result["missing_information"]
    assert result["recommended_actions"] == []


def test_rag_disease_overview_helper_is_kept() -> None:
    overview = rag_kb.list_all_diseases()
    assert isinstance(overview, str)
    assert "番茄叶霉病" in overview
    assert "甜菜根腐病" in overview
