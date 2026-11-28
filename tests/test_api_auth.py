"""API key + scope authentication tests (M4-3)."""

from __future__ import annotations

import base64
import json

import pytest

from acis.api import auth as auth_module

READ_KEY = "acis-read-key-0123456789abcdef0123456789"
WRITE_KEY = "acis-write-key-0123456789abcdef0123456789"
ADMIN_KEY = "acis-admin-key-0123456789abcdef0123456789"
PLAIN_KEY = "acis-plain-key-0123456789abcdef0123456789"
LEGACY_KEY = "acis-legacy-key-0123456789abcdef0123456789"

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _keys_payload(*entries: tuple[str, str, list[str]]) -> str:
    return json.dumps(
        {key: {"name": name, "scopes": scopes} for key, name, scopes in entries}
    )


@pytest.fixture
def gateway(monkeypatch, tmp_path):
    """Isolated gateway: no ambient credentials, temp uploads and database."""
    from fastapi.testclient import TestClient

    import acis.api.app as app_module
    import acis.knowledge.storage.db as database

    for name in ("ACIS_API_KEY", "ACIS_API_KEYS", "ACIS_REQUIRE_AUTH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AGRI_AI_KG_BACKEND", "memory")
    monkeypatch.setenv("AGRI_AI_RAG_BACKEND", "memory")
    monkeypatch.setattr(database, "_DB_PATH", tmp_path / "auth.sqlite3")
    monkeypatch.setattr(app_module, "upload_dir", lambda: tmp_path / "uploads")
    return TestClient(app_module.app)


def _configure(monkeypatch, *entries: tuple[str, str, list[str]]) -> None:
    monkeypatch.setenv("ACIS_API_KEYS", _keys_payload(*entries))


def test_health_is_public_without_any_configuration(gateway):
    response = gateway.get("/health")

    assert response.status_code == 200
    assert response.json()["auth_mode"] == "unconfigured"
    assert response.json()["auth_configured"] is False


def test_health_reports_multi_key_mode(gateway, monkeypatch):
    _configure(monkeypatch, (READ_KEY, "reader", ["diagnose:read"]))

    body = gateway.get("/health").json()

    assert body["status"] == "ok"
    assert body["auth_mode"] == "keys"
    assert body["auth_configured"] is True
    assert "diagnose:read" in body["active_scopes"]


def test_missing_key_is_401(gateway, monkeypatch):
    _configure(monkeypatch, (READ_KEY, "reader", ["diagnose:read"]))

    response = gateway.get("/decisions")

    assert response.status_code == 401
    assert response.json()["detail"] == "missing API key"
    assert response.headers["www-authenticate"] == "Bearer"


def test_invalid_key_is_401(gateway, monkeypatch):
    _configure(monkeypatch, (READ_KEY, "reader", ["diagnose:read"]))

    response = gateway.get("/decisions", headers={"X-API-Key": "not-the-key"})

    assert response.status_code == 401
    assert response.json()["detail"] == "invalid API key"


def test_valid_key_without_scope_is_403_naming_the_scope(gateway, monkeypatch):
    _configure(monkeypatch, (READ_KEY, "reader", ["diagnose:read"]))

    response = gateway.post(
        "/images",
        content=PNG_1X1,
        headers={"X-API-Key": READ_KEY, "Content-Type": "image/png"},
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "missing required scope: diagnose:write"


def test_read_scope_grants_read_route(gateway, monkeypatch):
    _configure(monkeypatch, (READ_KEY, "reader", ["diagnose:read"]))

    assert gateway.get("/decisions", headers={"X-API-Key": READ_KEY}).status_code == 200


def test_write_scope_grants_upload_route(gateway, monkeypatch):
    _configure(monkeypatch, (WRITE_KEY, "writer", ["diagnose:write"]))

    response = gateway.post(
        "/images",
        content=PNG_1X1,
        headers={"X-API-Key": WRITE_KEY, "Content-Type": "image/png"},
    )

    assert response.status_code == 200
    assert response.json()["size_bytes"] == len(PNG_1X1)


def test_write_scope_does_not_grant_read_route(gateway, monkeypatch):
    _configure(monkeypatch, (WRITE_KEY, "writer", ["diagnose:write"]))

    response = gateway.get("/decisions", headers={"X-API-Key": WRITE_KEY})

    assert response.status_code == 403
    assert "diagnose:read" in response.json()["detail"]


@pytest.mark.parametrize("scope", ["admin", "*"])
def test_admin_scope_grants_every_route(gateway, monkeypatch, scope):
    _configure(monkeypatch, (ADMIN_KEY, "root", [scope]))
    headers = {"X-API-Key": ADMIN_KEY}

    assert gateway.get("/decisions", headers=headers).status_code == 200
    upload = gateway.post(
        "/images", content=PNG_1X1, headers={**headers, "Content-Type": "image/png"}
    )
    assert upload.status_code == 200


def test_unrelated_scope_grants_nothing(gateway, monkeypatch):
    _configure(monkeypatch, (PLAIN_KEY, "tool", ["tools:execute"]))

    response = gateway.get("/decisions", headers={"X-API-Key": PLAIN_KEY})

    assert response.status_code == 403


def test_bearer_authorization_header_is_accepted(gateway, monkeypatch):
    _configure(monkeypatch, (READ_KEY, "reader", ["diagnose:read"]))

    response = gateway.get("/decisions", headers={"Authorization": f"Bearer {READ_KEY}"})

    assert response.status_code == 200


def test_unconfigured_gateway_keeps_legacy_503(gateway):
    assert gateway.get("/decisions").status_code == 503
    assert gateway.post("/images", content=PNG_1X1).status_code == 503


def test_legacy_single_key_mode_still_authenticates(gateway, monkeypatch):
    monkeypatch.setenv("ACIS_API_KEY", LEGACY_KEY)

    assert gateway.get("/decisions").status_code == 401
    assert gateway.get("/decisions", headers={"X-API-Key": LEGACY_KEY}).status_code == 200
    assert gateway.get("/health").json()["auth_mode"] == "legacy"


def test_multi_keys_take_precedence_over_legacy_key(gateway, monkeypatch):
    monkeypatch.setenv("ACIS_API_KEY", LEGACY_KEY)
    _configure(monkeypatch, (READ_KEY, "reader", ["diagnose:read"]))

    assert gateway.get("/decisions", headers={"X-API-Key": LEGACY_KEY}).status_code == 401
    assert gateway.get("/decisions", headers={"X-API-Key": READ_KEY}).status_code == 200


def test_require_auth_without_keys_fails_closed(gateway, monkeypatch):
    monkeypatch.setenv("ACIS_REQUIRE_AUTH", "1")

    assert gateway.get("/decisions").status_code == 401
    assert gateway.get("/decisions", headers={"X-API-Key": READ_KEY}).status_code == 401
    assert gateway.get("/health").status_code == 200


def test_public_routes_ignore_auth_mode(gateway, monkeypatch):
    _configure(monkeypatch, (READ_KEY, "reader", ["diagnose:read"]))

    assert gateway.get("/health").status_code == 200
    assert gateway.get("/site.webmanifest").status_code == 404


def test_plaintext_key_never_reaches_logs(gateway, monkeypatch, caplog):
    monkeypatch.setenv("ACIS_API_KEYS", "{not json " + READ_KEY)

    response = gateway.get("/health")

    assert response.status_code == 200
    assert response.json()["auth_configured"] is False
    assert READ_KEY not in caplog.text


def test_parse_api_keys_accepts_list_form():
    raw = json.dumps([{"api_key": READ_KEY, "subject": "reader", "scopes": "diagnose:read"}])

    credentials = auth_module.parse_api_keys(raw)

    assert [(c.name, sorted(c.scopes)) for c in credentials] == [("reader", ["diagnose:read"])]


def test_parse_api_keys_drops_unusable_entries():
    raw = json.dumps({"short": {"name": "short", "scopes": ["admin"]}, READ_KEY: ["admin"]})

    credentials = auth_module.parse_api_keys(raw)

    assert [c.name for c in credentials] == ["key-1"]
    assert credentials[0].allows("anything") is True


def test_parse_api_keys_returns_empty_on_invalid_json():
    assert auth_module.parse_api_keys("{oops") == ()


def test_scope_allows_is_case_sensitive_and_wildcard_aware():
    credential = auth_module.ApiCredential(key=READ_KEY, name="r", scopes=frozenset({"admin"}))

    assert credential.allows("diagnose:read") is True
    assert auth_module.ApiCredential(
        key=READ_KEY, name="r", scopes=frozenset({"Diagnose:Read"})
    ).allows("diagnose:read") is False
