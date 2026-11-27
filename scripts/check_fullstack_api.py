"""HTTP contract assertions for a running ACIS full-stack verification stack.

Used by ``scripts/verify_full_stack.ps1`` after Docker Compose is healthy.
Runs from the host and only needs the standard library.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

REQUIRED_STAGES = {
    "request",
    "perception",
    "memory",
    "experts",
    "debate",
    "critic",
    "judge",
    "planner",
    "tool_router",
    "metrics",
}


def _request(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    payload: dict | None = None,
    timeout: float = 180.0,
) -> tuple[int, bytes]:
    data = None
    request_headers = dict(headers or {})
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request_headers.setdefault("Content-Type", "application/json; charset=utf-8")
    request = urllib.request.Request(url, data=data, method=method, headers=request_headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.status), response.read()
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api-base", required=True)
    parser.add_argument("--api-key", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--qdrant-url", default="")
    parser.add_argument("--collection", default="agri_knowledge_v1")
    parser.add_argument("--real-agrikg", action="store_true")
    args = parser.parse_args()

    status, body = _request("GET", f"{args.api_base}/health")
    health_ok = status == 200
    root_status, root_body = _request("GET", f"{args.api_base}/")
    no_key_status, _ = _request("GET", f"{args.api_base}/decisions")
    auth_ok = no_key_status == 401

    session_status = 0
    session_cookie = ""
    try:
        session_request = urllib.request.Request(
            f"{args.api_base}/session", data=b"", method="POST"
        )
        with urllib.request.urlopen(session_request, timeout=15) as response:
            session_status = int(response.status)
            session_cookie = response.headers.get("Set-Cookie", "").split(";", 1)[0]
    except urllib.error.HTTPError as exc:
        session_status = int(exc.code)
    cookie_access_status, _ = (
        _request("GET", f"{args.api_base}/decisions", headers={"Cookie": session_cookie})
        if session_cookie
        else (0, b"")
    )

    diagnose_status, diagnose_body = _request(
        "POST",
        f"{args.api_base}/diagnose",
        headers={"X-API-Key": args.api_key},
        payload={
            "query": "温室A番茄叶片出现黄斑，叶背有灰色霉层，如何处理？",
            "use_llm_judge": False,
            "use_llm_critic": False,
        },
    )
    payload = json.loads(diagnose_body.decode("utf-8")) if diagnose_status == 200 else {}
    report = payload.get("report") or {}
    sources = report.get("knowledge_sources") or {}
    kg = sources.get("kg") or {}
    diseases = kg.get("diseases") or []
    triples = kg.get("triples") or []

    checks = {
        "health_200": health_ok,
        "root_serves_frontend": root_status == 200 and b'id="app"' in root_body,
        "decisions_requires_key": auth_ok,
        "session_cookie_issued": session_status == 200
        and session_cookie.startswith("acis_session="),
        "session_cookie_grants_access": cookie_access_status == 200,
        "diagnose_200": diagnose_status == 200,
        "decision_present": bool(payload.get("decision")),
        "kg_backend_neo4j": kg.get("backend") == "neo4j",
        "kg_diseases_present": bool(diseases),
        "kg_triples_present": bool(triples),
        "rag_status_success": sources.get("rag_status") == "success",
        "rag_sources_present": bool(sources.get("rag")),
        "evidence_present": bool(report.get("evidence")),
        "candidates_present": bool(report.get("candidates")),
        "debate_present": bool(payload.get("debate")),
        "full_trace": REQUIRED_STAGES <= set(payload.get("trace_stages") or []),
    }
    if args.real_agrikg:
        checks["real_agrikg_disease"] = any(
            name in diseases for name in ("番茄褐斑病", "番茄黑斑病", "番茄绵疫病")
        )
        checks["agrikg_scale"] = len(triples) > 18
    else:
        checks["seed_disease"] = any("番茄叶霉病" in name for name in diseases)
        checks["seed_triple"] = any("通风" in str(triple) for triple in triples)

    qdrant = {"points": 0, "checked": False}
    if args.qdrant_url:
        try:
            status, qdrant_body = _request(
                "GET", f"{args.qdrant_url}/collections/{args.collection}", timeout=15
            )
            if status == 200:
                data = json.loads(qdrant_body.decode("utf-8"))
                qdrant = {
                    "points": int(data["result"]["points_count"]),
                    "vector_size": data["result"]["config"]["params"]["vectors"]["size"],
                    "checked": True,
                }
        except (urllib.error.URLError, KeyError, ValueError):
            qdrant["checked"] = False
    checks["qdrant_points"] = qdrant["points"] > 0

    summary = {
        "checks": checks,
        "qdrant": qdrant,
        "diagnosis": {
            "decision": payload.get("decision"),
            "confidence": payload.get("confidence"),
            "judge_mode": payload.get("judge_mode"),
            "kg_backend": kg.get("backend"),
            "rag_status": sources.get("rag_status"),
            "kg_diseases": diseases,
            "kg_triples": len(triples),
            "evidence_count": len(report.get("evidence") or []),
            "candidates": len(report.get("candidates") or []),
            "trace_events": len((payload.get("trace") or {}).get("events") or []),
        },
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    failed = [name for name, ok in checks.items() if not ok]
    if failed:
        print(f"failed checks: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
