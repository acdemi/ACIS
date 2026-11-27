"""RAG 后端降级必须区分「配置错误」与「服务不可用」。

httpx 0.28 在构造 Client 时解析代理环境变量；NO_PROXY 里出现带方括号的 IPv6
字面量（如 [::1]）会生成 all://*[::1] 并抛 InvalidURL。这类错误和「Qdrant 没启动」
都会降级到 memory，但只有前者能由使用者修好，因此必须在 Trace 与告警里区分开，
并给出可操作提示。
"""
from __future__ import annotations

import httpx

import acis.agents.rag_memory_agent as rag_agent_module
import acis.knowledge.rag.retriever as retriever
from acis.agents.rag_memory_agent import RagMemoryAgent
from acis.core.types import RequestContext


def _force_qdrant_path(monkeypatch, exc: BaseException) -> None:
    monkeypatch.setattr(retriever, "_get_backend", lambda: "auto")
    monkeypatch.setattr(retriever, "_QDRANT_AVAILABLE", True)
    monkeypatch.setattr(retriever, "_memory_hits", lambda *_a, **_k: [])

    def boom(*_args, **_kwargs):
        raise exc

    monkeypatch.setattr(retriever, "_qdrant_hits", boom)


def test_proxy_config_error_is_classified_and_hinted(monkeypatch):
    _force_qdrant_path(monkeypatch, httpx.InvalidURL("Invalid port: ':1]'"))

    result = retriever.retrieve_with_backend("番茄 叶片 黄斑", "tomato")

    assert result["backend"] == "memory"
    assert result["retrieval_status"] == "fallback"
    assert result["fallback_reason"] == "qdrant_error"  # 兼容既有取值
    assert result["error_code"] == "qdrant_proxy_config_error"
    assert "NO_PROXY" in result["hint"]


def test_unreachable_backend_is_classified_as_outage(monkeypatch):
    _force_qdrant_path(monkeypatch, httpx.ConnectError("[WinError 10061] connection refused"))

    result = retriever.retrieve_with_backend("番茄 叶片 黄斑", "tomato")

    assert result["error_code"] == "qdrant_unreachable"
    assert "不可达" in result["hint"]


def test_unknown_failure_keeps_generic_code_without_hint(monkeypatch):
    _force_qdrant_path(monkeypatch, RuntimeError("unexpected"))

    result = retriever.retrieve_with_backend("番茄 叶片 黄斑", "tomato")

    assert result["error_code"] == "qdrant_error"
    assert result["hint"] is None


def test_explicit_qdrant_backend_reports_error_code(monkeypatch):
    monkeypatch.setattr(retriever, "_get_backend", lambda: "qdrant")
    monkeypatch.setattr(retriever, "_QDRANT_AVAILABLE", True)

    def boom(*_args, **_kwargs):
        raise httpx.InvalidURL("Invalid port: ':1]'")

    monkeypatch.setattr(retriever, "_qdrant_hits", boom)

    result = retriever.retrieve_with_backend("番茄 叶片 黄斑", "tomato")

    assert result["retrieval_status"] == "failed"
    assert result["error_code"] == "qdrant_proxy_config_error"
    assert "NO_PROXY" in result["hint"]


def test_rag_agent_surfaces_hint_in_warning(monkeypatch):
    monkeypatch.setattr(
        rag_agent_module,
        "retrieve_with_backend",
        lambda *_a, **_k: {
            "backend": "memory",
            "requested_backend": "auto",
            "retrieval_status": "fallback",
            "fallback_reason": "qdrant_error",
            "error": "Invalid port: ':1]'",
            "error_code": "qdrant_proxy_config_error",
            "hint": "请检查 NO_PROXY/no_proxy：含方括号 IPv6（如 [::1]）",
            "matches": [],
        },
    )

    output = RagMemoryAgent().run(
        RequestContext(query="番茄叶片黄斑", greenhouse_id="gh-a", crop="tomato")
    )

    assert output.evidence["error_code"] == "qdrant_proxy_config_error"
    joined = " ".join(output.warnings)
    assert "RAG 后端降级到 memory" in joined
    assert "NO_PROXY" in joined
