"""Repeatable full-stack verification for ACIS.

Starts an isolated Docker Compose stack (API + Qdrant + Neo4j), verifies real
backend readiness and data, runs a diagnosis with explicit ``qdrant``/``neo4j``
backends, optionally imports the real AgriKG subset, then runs the browser E2E
suite against the Docker-served frontend.

Usage::

    python scripts/verify_full_stack.py
    python scripts/verify_full_stack.py --agrikg-dir data/Agriculture_KnowledgeGraph-master
    python scripts/verify_full_stack.py --skip-e2e --keep

Evidence is written under ``results/fullstack-verify/<run-id>/``.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_API_KEY = "acis-fullstack-verify-key-0123456789abcdef"
DEFAULT_NEO4J_PASSWORD = "acis-verify-neo4j-password"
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


def _run(
    command: list[str],
    *,
    env: dict[str, str] | None = None,
    cwd: Path = ROOT,
    check: bool = True,
    capture: bool = True,
) -> subprocess.CompletedProcess[str]:
    print("+ " + " ".join(command), flush=True)
    result = subprocess.run(
        command,
        cwd=str(cwd),
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.STDOUT if capture else None,
        check=False,
    )
    if capture and result.stdout:
        print(result.stdout.rstrip(), flush=True)
    if check and result.returncode != 0:
        raise SystemExit(f"command failed ({result.returncode}): {' '.join(command)}")
    return result


def _http_json(url: str, *, timeout: float = 10.0) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _http_status(url: str, *, timeout: float = 10.0) -> int:
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return int(response.status)


def _post_json(url: str, payload: dict, headers: dict[str, str], *, timeout: float = 180.0) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json; charset=utf-8", **headers},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _wait_for(url: str, *, timeout: float = 120.0, label: str = "service") -> None:
    deadline = time.monotonic() + timeout
    last_error = "no response"
    while time.monotonic() < deadline:
        try:
            status = _http_status(url, timeout=5.0)
            if status == 200:
                print(f"ready: {label} ({url})", flush=True)
                return
            last_error = f"HTTP {status}"
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = str(exc)
        time.sleep(2)
    raise SystemExit(f"{label} did not become ready: {last_error}")


def _compose(
    base: list[str],
    env: dict[str, str],
    *args: str,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    return _run([*base, *args], env=env, check=check)


def _exec_python(
    base: list[str],
    env: dict[str, str],
    code: str,
    *extra_env: str,
) -> str:
    command = [*base, "exec", "-T"]
    for item in extra_env:
        command.extend(["-e", item])
    command.extend(["api", "python", "-c", code])
    result = _run(command, env=env)
    lines = [line for line in (result.stdout or "").strip().splitlines() if line.strip()]
    if not lines:
        raise SystemExit("container python produced no output")
    return lines[-1]


def _neo4j_counts(base: list[str], env: dict[str, str]) -> dict:
    code = (
        "import json, os;"
        "from neo4j import GraphDatabase;"
        "driver = GraphDatabase.driver('bolt://neo4j:7687',"
        " auth=('neo4j', os.environ['NEO4J_PASSWORD']));"
        "session = driver.session();"
        "counts = session.run('MATCH (n) RETURN count(n) AS nodes').single();"
        "rels = session.run('MATCH ()-[r]->() RETURN count(r) AS rels').single();"
        "diseases = session.run("
        "'MATCH (d:Disease) RETURN count(d) AS diseases').single();"
        "print(json.dumps({'nodes': counts['nodes'], 'rels': rels['rels'],"
        " 'diseases': diseases['diseases']}));"
        "driver.close()"
    )
    return json.loads(_exec_python(base, env, code))


def _seed_neo4j(base: list[str], env: dict[str, str]) -> None:
    seed_code = (
        "import os;"
        "from neo4j import GraphDatabase;"
        "driver = GraphDatabase.driver('bolt://neo4j:7687',"
        " auth=('neo4j', os.environ['NEO4J_PASSWORD']));"
        "session = driver.session();"
        "session.run(\"MERGE (d:Disease {title:'番茄叶霉病'}) "
        "SET d.detail='番茄叶片出现黄斑，叶背有灰色霉层，高湿条件下易发'\").consume();"
        "session.run(\"MERGE (e:HudongItem {title:'加强通风降湿'})\").consume();"
        "session.run(\"MATCH (d:Disease {title:'番茄叶霉病'}),"
        " (e:HudongItem {title:'加强通风降湿'}) "
        "MERGE (d)-[:RELATION {type:'防治'}]->(e)\").consume();"
        "driver.close();"
        "print('seeded')"
    )
    _exec_python(base, env, seed_code)


def _import_agrikg(base: list[str], env: dict[str, str], agrikg_dir: Path) -> None:
    volume = f"{agrikg_dir.resolve()}:/agrikg:ro"
    _compose(
        base,
        env,
        "run",
        "--rm",
        "-T",
        "--volume",
        volume,
        "--entrypoint",
        "python",
        "api",
        "scripts/import_agrikg.py",
        "--repo-dir",
        "/agrikg",
        "--disease-only",
        "--clean",
        "--yes",
    )


def _diagnose(api_base: str, api_key: str) -> dict:
    query = "温室A番茄叶片出现黄斑，叶背有灰色霉层，如何处理？"
    return _post_json(
        f"{api_base}/diagnose",
        {"query": query, "use_llm_judge": False, "use_llm_critic": False},
        {"X-API-Key": api_key},
    )


def _evaluate_diagnosis(payload: dict, *, real_agrikg: bool) -> dict[str, bool]:
    report = payload.get("report") or {}
    sources = report.get("knowledge_sources") or {}
    kg = sources.get("kg") or {}
    diseases = kg.get("diseases") or []
    triples = kg.get("triples") or []
    checks = {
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
    if real_agrikg:
        checks["real_agrikg_disease"] = any(
            name in diseases for name in ("番茄褐斑病", "番茄黑斑病", "番茄绵疫病")
        )
        checks["agrikg_scale"] = len(triples) > 18
    else:
        checks["seed_disease"] = any("番茄叶霉病" in name for name in diseases)
        checks["seed_triple"] = any("通风" in str(triple) for triple in triples)
    return checks


def _run_e2e(web_dir: Path, artifact_dir: Path, api_base: str, api_key: str) -> dict:
    cli = web_dir / "node_modules" / "@playwright" / "test" / "cli.js"
    if not cli.is_file():
        raise SystemExit(f"Playwright CLI not found: {cli}")
    env = os.environ.copy()
    env.update(
        {
            "ACIS_E2E_ARTIFACT_DIR": str(artifact_dir),
            "ACIS_E2E_OWNERSHIP_TOKEN": f"fullstack-{time.time_ns()}",
            "ACIS_E2E_EXTERNAL_BASE_URL": api_base,
            "ACIS_E2E_API_KEY": api_key,
            "ACIS_E2E_PORT": api_base.rsplit(":", 1)[-1],
        }
    )
    env.pop("ACIS_E2E_RUNTIME_DIR", None)
    artifact_dir.mkdir(parents=True, exist_ok=True)
    result = _run(
        [shutil.which("node") or "node", str(cli), "test"],
        env=env,
        cwd=web_dir,
        check=False,
    )
    results_file = artifact_dir / "results.json"
    summary = {"exit_code": result.returncode, "results": str(results_file)}
    if results_file.is_file():
        report = json.loads(results_file.read_text(encoding="utf-8"))
        summary["stats"] = report.get("stats", {})
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="ACIS Docker full-stack verification")
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--api-port", type=int, default=18080)
    parser.add_argument("--qdrant-port", type=int, default=16333)
    parser.add_argument("--neo4j-http-port", type=int, default=17475)
    parser.add_argument("--neo4j-bolt-port", type=int, default=17687)
    parser.add_argument("--api-key", default=DEFAULT_API_KEY)
    parser.add_argument("--neo4j-password", default=DEFAULT_NEO4J_PASSWORD)
    parser.add_argument("--agrikg-dir", type=Path, default=None)
    parser.add_argument("--skip-build", action="store_true")
    parser.add_argument("--skip-e2e", action="store_true")
    parser.add_argument("--keep", action="store_true", help="leave containers running")
    args = parser.parse_args()

    run_id = args.run_id or datetime.now().strftime("%Y%m%d-%H%M%S")
    project = f"acis-verify-{run_id.lower()}"
    evidence = ROOT / "results" / "fullstack-verify" / run_id
    data_dir = evidence / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    api_base = f"http://127.0.0.1:{args.api_port}"

    env = os.environ.copy()
    env.update(
        {
            "ACIS_API_KEY": args.api_key,
            "NEO4J_PASSWORD": args.neo4j_password,
            "ACIS_API_PORT": str(args.api_port),
            "ACIS_QDRANT_PORT": str(args.qdrant_port),
            "ACIS_NEO4J_HTTP_PORT": str(args.neo4j_http_port),
            "ACIS_NEO4J_BOLT_PORT": str(args.neo4j_bolt_port),
            "ACIS_API_DATA_DIR": str(data_dir),
        }
    )
    base = [
        "docker",
        "compose",
        "-p",
        project,
        "-f",
        "docker-compose.yml",
        "-f",
        "docker-compose.verify.yml",
    ]

    summary: dict = {
        "run_id": run_id,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "project": project,
        "api_base": api_base,
        "ports": {
            "api": args.api_port,
            "qdrant": args.qdrant_port,
            "neo4j_http": args.neo4j_http_port,
            "neo4j_bolt": args.neo4j_bolt_port,
        },
        "agrikg": str(args.agrikg_dir) if args.agrikg_dir else "seed",
        "checks": {},
    }
    failure: str | None = None
    try:
        _run(["docker", "info"], check=True)
        _compose(base, env, "config", "--quiet")
        if not args.skip_build:
            _compose(base, env, "build", "api")
        _compose(base, env, "up", "-d")
        _wait_for(f"{api_base}/health", timeout=180, label="api")
        _wait_for(f"http://127.0.0.1:{args.qdrant_port}/healthz", timeout=120, label="qdrant")
        summary["neo4j_before"] = _neo4j_counts(base, env)

        _exec_python(
            base,
            env,
            "import json;"
            "from acis.knowledge.rag.retriever import index_builtin_knowledge;"
            "print(json.dumps({'indexed': index_builtin_knowledge()}))",
        )
        collection = _http_json(
            f"http://127.0.0.1:{args.qdrant_port}/collections/agri_knowledge_v1"
        )
        summary["qdrant"] = {
            "points": collection["result"]["points_count"],
            "vector_size": collection["result"]["config"]["params"]["vectors"]["size"],
        }
        if summary["qdrant"]["points"] <= 0:
            raise SystemExit("Qdrant collection has no points after indexing")

        if args.agrikg_dir:
            _import_agrikg(base, env, args.agrikg_dir)
        else:
            _seed_neo4j(base, env)
        summary["neo4j_after"] = _neo4j_counts(base, env)
        if summary["neo4j_after"]["diseases"] <= 0:
            raise SystemExit("Neo4j has no :Disease nodes after initialisation")

        payload = _diagnose(api_base, args.api_key)
        (evidence / "diagnose.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        checks = _evaluate_diagnosis(payload, real_agrikg=bool(args.agrikg_dir))
        summary["checks"] = checks
        summary["diagnosis"] = {
            "decision": payload.get("decision"),
            "confidence": payload.get("confidence"),
            "judge_mode": payload.get("judge_mode"),
            "kg_backend": ((payload.get("report") or {}).get("knowledge_sources") or {})
            .get("kg", {})
            .get("backend"),
            "rag_status": ((payload.get("report") or {}).get("knowledge_sources") or {}).get(
                "rag_status"
            ),
            "kg_diseases": ((payload.get("report") or {}).get("knowledge_sources") or {})
            .get("kg", {})
            .get("diseases", []),
            "kg_triples": len(
                ((payload.get("report") or {}).get("knowledge_sources") or {})
                .get("kg", {})
                .get("triples", [])
            ),
            "evidence_count": len((payload.get("report") or {}).get("evidence", [])),
            "candidates": len((payload.get("report") or {}).get("candidates", [])),
            "trace_events": len((payload.get("trace") or {}).get("events", [])),
        }
        failed = [name for name, ok in checks.items() if not ok]
        if failed:
            raise SystemExit(f"diagnosis contract checks failed: {failed}")

        if not args.skip_e2e:
            summary["e2e"] = _run_e2e(
                ROOT / "web", evidence / "e2e", api_base, args.api_key
            )
            if summary["e2e"]["exit_code"] != 0:
                raise SystemExit("browser E2E failed")
        passed = True
    except SystemExit as exc:
        failure = str(exc)
        passed = False
        logs = _compose(base, env, "logs", "--no-color", "--tail=200", check=False)
        (evidence / "compose.log").write_text(logs.stdout or "", encoding="utf-8")
    finally:
        if not args.keep:
            _compose(base, env, "down", "-v", "--remove-orphans", check=False)
        summary["finished_at"] = datetime.now(timezone.utc).isoformat()
        summary["passed"] = passed
        if failure:
            summary["failure"] = failure
        (evidence / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)

    if not passed:
        print(f"full-stack verification failed: {failure}", file=sys.stderr)
        return 1
    print(f"full-stack verification passed; evidence: {evidence}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
