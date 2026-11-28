"""POST /session client boundary: loopback convenience must not be remote-open."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import acis.api.app as app_module
import acis.knowledge.storage.db as database

SESSION_KEY = "acis-session-key-0123456789abcdef01234567"


@pytest.fixture
def configured(monkeypatch, tmp_path):
    for name in ("ACIS_API_KEY", "ACIS_API_KEYS", "ACIS_REQUIRE_AUTH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ACIS_API_KEY", SESSION_KEY)
    monkeypatch.setenv("AGRI_AI_KG_BACKEND", "memory")
    monkeypatch.setenv("AGRI_AI_RAG_BACKEND", "memory")
    monkeypatch.setattr(database, "_DB_PATH", tmp_path / "session.sqlite3")
    monkeypatch.setattr(app_module, "upload_dir", lambda: tmp_path / "uploads")


@pytest.fixture
def gateway(configured):
    return TestClient(app_module.app)


def _remote_client(host: str = "203.0.113.10") -> TestClient:
    """TestClient whose ASGI scope reports a non-loopback peer address."""

    async def remote_app(scope, receive, send):
        scope = dict(scope)
        scope["client"] = (host, 54321)
        await app_module.app(scope, receive, send)

    return TestClient(remote_app)


def test_session_allows_testclient_loopback(gateway):
    response = gateway.post("/session")

    assert response.status_code == 200
    assert "acis_session" in response.cookies


def test_session_rejects_remote_client_without_key(configured):
    response = _remote_client().post("/session")

    assert response.status_code == 403
    assert "acis_session" not in response.cookies


def test_session_allows_remote_client_with_valid_key(configured):
    response = _remote_client().post(
        "/session", headers={"X-API-Key": SESSION_KEY}
    )

    assert response.status_code == 200
    assert "acis_session" in response.cookies


def test_session_rejects_remote_client_with_wrong_key(configured):
    response = _remote_client().post(
        "/session", headers={"X-API-Key": "x" * 32}
    )

    assert response.status_code == 403
    assert "acis_session" not in response.cookies
