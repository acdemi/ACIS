"""FastAPI gateway for the agriculture Agent orchestrator."""
from __future__ import annotations

import logging
import os
import warnings
from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi import Path as APIPath
from fastapi.responses import JSONResponse
from PIL import Image
from pydantic import BaseModel, Field
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from acis import __version__
from acis.api.auth import (
    ACTIVE_SCOPES,
    MIN_API_KEY_LENGTH,
    MODE_KEYS,
    MODE_UNCONFIGURED,
    SESSION_COOKIE,
    SESSION_TTL_SECONDS,
    Scope,
    api_key_is_usable,
    api_key_matches,
    authenticate_identity,
    extract_api_key,
    issue_session_token,
    load_auth_policy,
    require_scope,
    session_signature,
    session_token_valid,
)
from acis.config import load_env, upload_dir, web_dist_dir
from acis.core.orchestrator import AgentOrchestrator, _decision_payload
from acis.utils.judge_runtime import resolve_judge_config

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Entry-point initialisation: load .env once when the ASGI app starts."""
    load_env()
    if not _api_key_is_valid(os.environ.get("ACIS_API_KEY", "").strip()):
        logger.error(
            "ACIS_API_KEY is missing or shorter than %d characters; "
            "protected routes will return 503",
            MIN_API_KEY_LENGTH,
        )
    yield


app = FastAPI(title="Agri AI Gateway", version=__version__, lifespan=lifespan)
WEB_DIST_DIR = web_dist_dir()
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_IMAGE_PIXELS = 40_000_000
ALLOWED_IMAGE_FORMATS = {
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".png": "PNG",
    ".bmp": "BMP",
}
ALLOWED_IMAGE_MIME_TYPES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/bmp": ".bmp",
}
# Credential primitives live in acis.api.auth; these aliases keep the historical
# private names importable (see tests/test_delivery_contract.py).
_api_key_is_valid = api_key_is_usable
_api_key_matches = api_key_matches
_session_signature = session_signature
_issue_session_token = issue_session_token
_session_token_valid = session_token_valid


LOOPBACK_CLIENT_HOSTS = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})


def _same_origin_request(request: Request) -> bool:
    """Reject cross-site session minting while allowing non-browser clients."""
    origin = request.headers.get("origin", "").rstrip("/")
    if not origin:
        return True
    return origin == str(request.base_url).rstrip("/")


def _client_host(request: Request) -> str:
    client = getattr(request, "client", None)
    return str(getattr(client, "host", "") or "").strip().lower()


def _is_loopback_client(request: Request) -> bool:
    host = _client_host(request)
    if host.startswith("::ffff:"):
        host = host[len("::ffff:"):]
    return host in LOOPBACK_CLIENT_HOSTS


def _session_request_allowed(request: Request, expected: str) -> bool:
    """Loopback browsers may mint a session; remote callers must prove the key."""
    if not _same_origin_request(request):
        return False
    if _is_loopback_client(request):
        return True
    provided = extract_api_key(request)
    return bool(provided) and api_key_matches(provided, expected)


class DiagnoseRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    image_path: str | None = Field(default=None, max_length=512)
    use_llm_judge: bool = False
    use_llm_critic: bool = False


@app.middleware("http")
async def require_api_key(
    request: Request, call_next: RequestResponseEndpoint
) -> Response:
    """Reject unauthenticated callers before routing.

    Identity only: per-route `require_scope(...)` dependencies decide the 403s.
    `/health`, `/session` and the static frontend stay reachable without a key.
    """
    path = request.url.path
    public_frontend = (
        path == "/"
        or path.startswith("/assets/")
        or path == "/favicon.ico"
        or path == "/site.webmanifest"
    )
    if path in {"/health", "/session"} or public_frontend:
        return await call_next(request)
    try:
        authenticate_identity(request)
    except HTTPException as exc:
        return JSONResponse(
            status_code=exc.status_code, content={"detail": exc.detail}, headers=exc.headers
        )
    return await call_next(request)


@app.post("/session")
def create_session(request: Request) -> Response:
    """Mint a short-lived local session cookie for the same-origin Web UI.

    The static frontend no longer asks the user to paste the API key. Browsers
    receive an HttpOnly, SameSite=Strict, signed cookie instead; programmatic
    clients can keep using ``X-API-Key``. Only loopback callers mint a cookie
    without proving the key, so exposing the API beyond localhost cannot turn
    this convenience into an unauthenticated admin session.
    """
    policy = load_auth_policy()
    if policy.mode == MODE_KEYS:
        raise HTTPException(
            status_code=503,
            detail="session cookies are only available in single-key mode; send X-API-Key",
        )
    expected = os.environ.get("ACIS_API_KEY", "").strip()
    if not _api_key_is_valid(expected):
        raise HTTPException(
            status_code=503,
            detail="ACIS_API_KEY must contain at least 32 characters",
        )
    if not _session_request_allowed(request, expected):
        raise HTTPException(
            status_code=403,
            detail="session is available to loopback clients or a valid API key",
        )
    response = JSONResponse({"status": "ok", "expires_in": SESSION_TTL_SECONDS})
    response.set_cookie(
        SESSION_COOKIE,
        _issue_session_token(expected),
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
        path="/",
    )
    response.headers["Cache-Control"] = "no-store"
    return response


def _frontend_file(relative_path: str) -> Path:
    root = WEB_DIST_DIR.resolve()
    candidate = (root / relative_path).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        raise HTTPException(status_code=404, detail="frontend asset not found") from None
    if not candidate.is_file():
        raise HTTPException(status_code=404, detail="frontend asset not found")
    return candidate


def _validate_image_path(image_path: str | None) -> str | None:
    if image_path is None:
        return None

    upload_root = upload_dir().resolve()
    try:
        candidate = Path(image_path).resolve(strict=True)
        candidate.relative_to(upload_root)
    except (OSError, RuntimeError, ValueError):
        raise HTTPException(
            status_code=422,
            detail="image_path must refer to a staged upload under the upload directory",
        ) from None

    suffix = candidate.suffix.lower()
    if not candidate.is_file() or suffix not in ALLOWED_IMAGE_FORMATS:
        raise HTTPException(status_code=422, detail="image_path is not a supported image")
    try:
        image_size = candidate.stat().st_size
    except OSError:
        raise HTTPException(status_code=422, detail="image_path is not accessible") from None
    if image_size > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="image exceeds the 10 MiB limit")
    try:
        image_bytes = candidate.read_bytes()
    except OSError:
        raise HTTPException(status_code=422, detail="image_path is not accessible") from None
    if len(image_bytes) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="image exceeds the 10 MiB limit")
    _validate_image_content(image_bytes, ALLOWED_IMAGE_FORMATS[suffix])
    return str(candidate)


def _validate_image_content(image_bytes: bytes, expected_format: str) -> None:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(image_bytes)) as image:
                if image.format != expected_format:
                    raise HTTPException(
                        status_code=422,
                        detail="image content does not match its file extension",
                    )
                if image.width * image.height > MAX_IMAGE_PIXELS:
                    raise HTTPException(
                        status_code=413, detail="image exceeds the 40 MP limit"
                    )
                image.verify()
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise HTTPException(status_code=413, detail="image exceeds the 40 MP limit") from None
    except (OSError, SyntaxError, ValueError):
        raise HTTPException(status_code=422, detail="image content is invalid") from None


@app.post("/images", dependencies=[Depends(require_scope(Scope.DIAGNOSE_WRITE))])
async def upload_image(request: Request) -> dict[str, object]:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].lower()
    suffix = ALLOWED_IMAGE_MIME_TYPES.get(content_type)
    if suffix is None:
        raise HTTPException(status_code=415, detail="unsupported image content type")

    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared_size = int(content_length)
        except ValueError:
            raise HTTPException(status_code=400, detail="invalid content length") from None
        if declared_size < 0:
            raise HTTPException(status_code=400, detail="invalid content length")
        if declared_size > MAX_IMAGE_BYTES:
            raise HTTPException(status_code=413, detail="image exceeds the 10 MiB limit")

    image_bytes = bytearray()
    async for chunk in request.stream():
        image_bytes.extend(chunk)
        if len(image_bytes) > MAX_IMAGE_BYTES:
            raise HTTPException(status_code=413, detail="image exceeds the 10 MiB limit")
    if not image_bytes:
        raise HTTPException(status_code=422, detail="image content is empty")
    _validate_image_content(bytes(image_bytes), ALLOWED_IMAGE_FORMATS[suffix])

    upload_root = upload_dir().resolve()
    target = upload_root / f"{uuid4().hex}{suffix}"
    try:
        upload_root.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as image_file:
            image_file.write(image_bytes)
    except OSError as exc:
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
        logger.error("image upload failed: %s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="image upload failed") from None

    return {
        "image_path": str(target.resolve()),
        "size_bytes": len(image_bytes),
        "content_type": content_type,
    }


@app.get("/health")
def health() -> dict[str, object]:
    """Public readiness probe: always 200, never exposes key material."""
    policy = load_auth_policy()
    return {
        "status": "ok",
        "judge_configured": resolve_judge_config().configured,
        "auth_mode": policy.mode,
        "auth_configured": policy.mode != MODE_UNCONFIGURED,
        "active_scopes": sorted(ACTIVE_SCOPES),
    }


@app.post("/diagnose", dependencies=[Depends(require_scope(Scope.DIAGNOSE_WRITE))])
def diagnose(request: DiagnoseRequest) -> dict:
    image_path = _validate_image_path(request.image_path)
    try:
        orchestrator = AgentOrchestrator(
            use_llm_judge=request.use_llm_judge, use_llm_critic=request.use_llm_critic
        )
        decision = orchestrator.run(request.query, image_path)
        return _decision_payload(decision, orchestrator.last_trace)
    except ValueError as exc:
        logger.info("diagnose rejected: %s", type(exc).__name__)
        raise HTTPException(status_code=422, detail="invalid diagnosis input") from None
    except Exception as exc:  # boundary: never leak a bare 500/stack trace
        logger.error("diagnose failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=500,
            detail=f"diagnosis failed: {type(exc).__name__}",
        ) from None


@app.get("/decisions", dependencies=[Depends(require_scope(Scope.DIAGNOSE_READ))])
def list_decisions(limit: int = Query(default=50, ge=1, le=200)) -> list[dict]:
    from acis.knowledge.storage.repository import list_decisions as _list
    return _list(limit)


@app.get("/decisions/{decision_id}", dependencies=[Depends(require_scope(Scope.DIAGNOSE_READ))])
def get_decision(decision_id: int = APIPath(ge=1)) -> dict:
    from acis.knowledge.storage.repository import get_decision as _get
    d = _get(decision_id)
    if d is None:
        raise HTTPException(status_code=404, detail="decision not found")
    return d

class FeedbackRequest(BaseModel):
    feedback: Literal["correct", "incorrect", "partial"]
    note: str = Field(default="", max_length=2000)


@app.post(
    "/decisions/{decision_id}/feedback",
    dependencies=[Depends(require_scope(Scope.DIAGNOSE_WRITE))],
)
def set_feedback(
    decision_id: int = APIPath(ge=1), request: FeedbackRequest = ...
) -> dict:
    """人工复核反馈：标记决策正确/错误，回灌案例库。"""
    from acis.knowledge.storage.repository import set_feedback as _set
    d = _set(decision_id, request.feedback, request.note)
    if d is None:
        raise HTTPException(status_code=404, detail="decision not found")
    return d


class OutcomeRequest(BaseModel):
    outcome: Literal["有效", "无效", "部分有效"]
    note: str = Field(default="", max_length=2000)


@app.post(
    "/decisions/{decision_id}/outcome",
    dependencies=[Depends(require_scope(Scope.DIAGNOSE_WRITE))],
)
def set_outcome(
    decision_id: int = APIPath(ge=1), request: OutcomeRequest = ...
) -> dict:
    """ACIS 2.0: 记录决策实际结果（有效/无效/部分有效），供经验回放 Agent 召回。"""
    from acis.knowledge.storage.repository import set_outcome as _set
    d = _set(decision_id, request.outcome, request.note)
    if d is None:
        raise HTTPException(status_code=404, detail="decision not found")
    return d


@app.get("/", include_in_schema=False)
def frontend_index():
    from fastapi.responses import FileResponse

    return FileResponse(_frontend_file("index.html"))


@app.get("/assets/{asset_path:path}", include_in_schema=False)
def frontend_asset(asset_path: str):
    from fastapi.responses import FileResponse

    return FileResponse(_frontend_file(f"assets/{asset_path}"))


@app.get("/favicon.ico", include_in_schema=False)
def frontend_favicon():
    from fastapi.responses import FileResponse

    return FileResponse(_frontend_file("favicon.ico"))
