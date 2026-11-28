"""API authentication: legacy single key + multi-key scopes (M4-3).

Credential sources, in precedence order:

1. ``ACIS_API_KEYS`` — JSON map or list of keys with ``name`` + ``scopes``.
2. ``ACIS_REQUIRE_AUTH`` truthy — strict mode with no accepted keys (fail closed).
3. ``ACIS_API_KEY`` — the legacy single key plus its signed session cookie.
4. Nothing configured — protected routes keep answering 503 (legacy behaviour).

Keys are compared with :func:`hmac.compare_digest`; plaintext key material never
reaches logs, tracebacks or response bodies.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from fastapi import HTTPException, Request

logger = logging.getLogger(__name__)

MIN_API_KEY_LENGTH = 32
SESSION_COOKIE = "acis_session"
SESSION_TTL_SECONDS = 12 * 60 * 60

MODE_KEYS = "keys"
MODE_LEGACY = "legacy"
MODE_UNCONFIGURED = "unconfigured"

ACTIVE_SCOPES = frozenset({"diagnose:read", "diagnose:write", "tools:execute"})


class Scope:
    """Scopes understood by the gateway; ``admin``/``*`` grant everything."""

    DIAGNOSE_READ = "diagnose:read"
    DIAGNOSE_WRITE = "diagnose:write"
    TOOLS_EXECUTE = "tools:execute"
    ADMIN = "admin"
    WILDCARD = "*"


def api_key_is_usable(value: str) -> bool:
    """A usable key is ASCII and at least :data:`MIN_API_KEY_LENGTH` bytes."""
    try:
        return len(value.encode("ascii")) >= MIN_API_KEY_LENGTH
    except (UnicodeEncodeError, AttributeError):
        return False


def api_key_matches(provided: str, expected: str) -> bool:
    """Constant-time comparison; non-ASCII input never raises."""
    try:
        provided_bytes = provided.encode("ascii")
        expected_bytes = expected.encode("ascii")
    except (UnicodeEncodeError, AttributeError):
        return False
    return hmac.compare_digest(provided_bytes, expected_bytes)


def session_signature(payload: str, key: str) -> str:
    return hmac.new(key.encode("ascii"), payload.encode("ascii"), hashlib.sha256).hexdigest()


def issue_session_token(expected: str) -> str:
    """Issue a stateless, signed, expiring local-session token."""
    expires_at = int(time.time()) + SESSION_TTL_SECONDS
    payload = f"{expires_at}.{secrets.token_urlsafe(12)}"
    signature = session_signature(payload, expected)
    return base64.urlsafe_b64encode(f"{payload}.{signature}".encode("ascii")).decode("ascii")


def session_token_valid(token: str, expected: str) -> bool:
    if not token or not expected:
        return False
    try:
        decoded = base64.urlsafe_b64decode(token.encode("ascii")).decode("ascii")
        payload, signature = decoded.rsplit(".", 1)
        expires_at = int(payload.split(".", 1)[0])
    except (ValueError, UnicodeDecodeError):
        return False
    if expires_at < int(time.time()):
        return False
    return hmac.compare_digest(signature, session_signature(payload, expected))


@dataclass(frozen=True)
class ApiCredential:
    """One configured key. ``key`` is never logged or returned."""

    key: str
    name: str
    scopes: frozenset[str]

    def allows(self, scope: str) -> bool:
        return bool(self.scopes & {Scope.ADMIN, Scope.WILDCARD}) or scope in self.scopes


@dataclass(frozen=True)
class ApiPrincipal:
    """The authenticated caller attached to ``request.state.principal``."""

    name: str
    scopes: frozenset[str]
    mode: str

    def allows(self, scope: str) -> bool:
        return bool(self.scopes & {Scope.ADMIN, Scope.WILDCARD}) or scope in self.scopes


@dataclass(frozen=True)
class AuthPolicy:
    mode: str
    credentials: tuple[ApiCredential, ...] = ()
    legacy_key: str = ""


def _is_truthy(raw: str | None) -> bool:
    return (raw or "").strip().lower() in {"1", "true", "yes", "on"}


def _normalise_scopes(raw: Any) -> frozenset[str]:
    if raw is None:
        return frozenset()
    if isinstance(raw, str):
        items: Sequence[Any] = [part for part in raw.replace(",", " ").split() if part]
    elif isinstance(raw, Sequence):
        items = raw
    else:
        return frozenset()
    return frozenset(str(item).strip() for item in items if str(item).strip())


def _credential_from_mapping(key: Any, value: Any, index: int) -> tuple[str, str, Any] | None:
    if not isinstance(key, str) or not key.strip():
        logger.error("ACIS_API_KEYS entry #%d ignored: key must be a non-empty string", index)
        return None
    if isinstance(value, Mapping):
        name = value.get("name") or value.get("subject") or f"key-{index}"
        return key.strip(), str(name), value.get("scopes")
    if isinstance(value, str):
        return key.strip(), value, None
    return key.strip(), f"key-{index}", value


@lru_cache(maxsize=4)
def _parse_api_keys(raw: str) -> tuple[ApiCredential, ...]:
    raw = (raw or "").strip()
    if not raw:
        return ()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        logger.error("ACIS_API_KEYS is not valid JSON; multi-key auth stays disabled")
        return ()
    entries: list[tuple[str, str, Any] | None] = []
    if isinstance(data, Mapping):
        entries = [
            _credential_from_mapping(key, value, index)
            for index, (key, value) in enumerate(data.items())
        ]
    elif isinstance(data, Sequence) and not isinstance(data, (str, bytes)):
        for index, item in enumerate(data):
            if not isinstance(item, Mapping):
                logger.error("ACIS_API_KEYS entry #%d ignored: expected an object", index)
                continue
            key = item.get("key") or item.get("api_key")
            name = item.get("name") or item.get("subject") or f"key-{index}"
            entries.append(_credential_from_mapping(key, {"name": name, "scopes": item.get("scopes")}, index))
    else:
        logger.error("ACIS_API_KEYS must be a JSON object or array; multi-key auth stays disabled")
        return ()

    credentials: list[ApiCredential] = []
    for entry in entries:
        if entry is None:
            continue
        key, name, scopes = entry
        if not api_key_is_usable(key):
            logger.error(
                "ACIS_API_KEYS entry #%d ignored: key must be ASCII and >= %d chars",
                len(credentials),
                MIN_API_KEY_LENGTH,
            )
            continue
        credentials.append(ApiCredential(key=key, name=name, scopes=_normalise_scopes(scopes)))
    if not credentials and raw:
        logger.error("ACIS_API_KEYS configured but yielded no usable key; auth stays unconfigured")
    return tuple(credentials)


def parse_api_keys(raw: str) -> tuple[ApiCredential, ...]:
    """Parse ``ACIS_API_KEYS``; unusable entries are dropped and never logged."""
    return _parse_api_keys(raw or "")


def load_auth_policy(env: Mapping[str, str] | None = None) -> AuthPolicy:
    """Resolve the active auth policy from environment configuration."""
    source: Mapping[str, str] = __import__("os").environ if env is None else env
    credentials = parse_api_keys(source.get("ACIS_API_KEYS", ""))
    if credentials:
        return AuthPolicy(mode=MODE_KEYS, credentials=credentials)
    if _is_truthy(source.get("ACIS_REQUIRE_AUTH")):
        logger.error("ACIS_REQUIRE_AUTH is on but no usable ACIS_API_KEYS entry exists; denying all"
                     " protected requests")
        return AuthPolicy(mode=MODE_KEYS, credentials=())
    legacy_key = (source.get("ACIS_API_KEY") or "").strip()
    if api_key_is_usable(legacy_key):
        return AuthPolicy(mode=MODE_LEGACY, legacy_key=legacy_key)
    return AuthPolicy(mode=MODE_UNCONFIGURED)


def extract_api_key(request: Request) -> str:
    """``X-API-Key`` first, then ``Authorization: Bearer <key>``."""
    header = (request.headers.get("X-API-Key") or "").strip()
    if header:
        return header
    authorization = (request.headers.get("Authorization") or "").strip()
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() == "bearer":
        return value.strip()
    return ""


def _match_credential(
    provided: str, credentials: tuple[ApiCredential, ...]
) -> ApiCredential | None:
    """Compare against every key (no early exit) and return the winner."""
    matched: ApiCredential | None = None
    for credential in credentials:
        if api_key_matches(provided, credential.key):
            matched = credential
    return matched


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=401, detail=detail, headers={"WWW-Authenticate": "Bearer"}
    )


def authenticate_identity(request: Request) -> ApiPrincipal:
    """Resolve the caller without checking a scope (401/503 on failure)."""
    policy = load_auth_policy()
    if policy.mode == MODE_UNCONFIGURED:
        raise HTTPException(
            status_code=503,
            detail=f"ACIS_API_KEY must contain at least {MIN_API_KEY_LENGTH} characters",
        )
    if policy.mode == MODE_KEYS:
        provided = extract_api_key(request)
        if not provided:
            raise _unauthorized("missing API key")
        credential = _match_credential(provided, policy.credentials)
        if credential is None:
            raise _unauthorized("invalid API key")
        principal = ApiPrincipal(
            name=credential.name, scopes=credential.scopes, mode=MODE_KEYS
        )
    else:
        provided = extract_api_key(request)
        session = request.cookies.get(SESSION_COOKIE, "")
        if not (
            api_key_matches(provided, policy.legacy_key)
            or session_token_valid(session, policy.legacy_key)
        ):
            raise _unauthorized("Unauthorized")
        principal = ApiPrincipal(
            name="legacy",
            scopes=frozenset({Scope.ADMIN}) | ACTIVE_SCOPES,
            mode=MODE_LEGACY,
        )
    request.state.principal = principal
    return principal


def authenticate_request(request: Request, required_scope: str) -> ApiPrincipal:
    """Resolve the caller and enforce one scope (403 when it is missing)."""
    principal = authenticate_identity(request)
    if not principal.allows(required_scope):
        raise HTTPException(
            status_code=403, detail=f"missing required scope: {required_scope}"
        )
    return principal

def require_scope(scope: str) -> Callable[[Request], ApiPrincipal]:
    """FastAPI dependency factory enforcing one scope on a route."""

    def dependency(request: Request) -> ApiPrincipal:
        return authenticate_request(request, scope)

    dependency.__name__ = f"require_scope_{scope.replace(':', '_').replace('*', 'all')}"
    return dependency