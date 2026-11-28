"""One-command datastore bootstrap and empty-store guard for the AgriKG stack.

The runtime degrades *quietly* when a store is missing or empty:
``acis/knowledge/rag/retriever.py`` falls back to in-memory disease hits and
``acis/knowledge/kg/adapter.py`` falls back to ``DISEASE_DB``.  A cold container
therefore looks healthy while answering from built-in fallback data.  This entry
point probes both stores *before* doing any work, chains the two existing CLIs,
and re-verifies the result:

    python -m scripts.init_datastores --check     # read-only store report
    python -m scripts.init_datastores --dry-run   # probe, then print the plan
    python -m scripts.init_datastores             # probe, index, import, re-probe

Exit codes: ``0`` healthy, ``2`` store unreachable, ``3`` store empty,
``1`` precondition or chain-step failure (for example a missing AgriKG checkout).
Store targets come from the environment variables the rest of the repo already
reads (``QDRANT_URL``, ``QDRANT_COLLECTION``, ``NEO4J_URI``, ``NEO4J_USER``,
``NEO4J_PASSWORD``); no new variable names are introduced.
"""

from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from acis import config as acis_config

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_UNREACHABLE = 2
EXIT_EMPTY = 3

AGRIKG_REPO_DIR = "data/Agriculture_KnowledgeGraph-master"
DEFAULT_NEO4J_URI = "bolt://localhost:7687"
DEFAULT_NEO4J_USER = "neo4j"
PROBE_TIMEOUT_SECONDS = 5.0

EMPTY_STORE_WARNING = (
    "!! EMPTY DATASTORE - the runtime would answer from built-in fallback data "
    "instead of the deployed stores"
)


@dataclass(frozen=True)
class StoreState:
    """Outcome of one store probe (``detail`` never contains credentials)."""

    name: str
    reachable: bool
    count: int | None
    detail: str

    @property
    def ok(self) -> bool:
        return self.reachable and bool(self.count)


@dataclass(frozen=True)
class Step:
    """One command of the initialization chain."""

    name: str
    argv: tuple[str, ...]
    purpose: str
    env: dict[str, str] = field(default_factory=dict)


def _qdrant_client(url: str, timeout: float = PROBE_TIMEOUT_SECONDS) -> Any:
    from qdrant_client import QdrantClient

    return QdrantClient(url=url, timeout=timeout, check_compatibility=False)


def _neo4j_driver(
    uri: str, user: str, password: str, timeout: float = PROBE_TIMEOUT_SECONDS
) -> Any:
    from neo4j import GraphDatabase

    return GraphDatabase.driver(uri, auth=(user, password), connection_timeout=timeout)


def probe_qdrant(
    url: str, collection: str, *, timeout: float = PROBE_TIMEOUT_SECONDS
) -> StoreState:
    """Report the collection point count, or an explicit empty/unreachable state."""
    try:
        client = _qdrant_client(url, timeout)
        names = sorted(item.name for item in client.get_collections().collections)
    except Exception as exc:  # noqa: BLE001  any client/transport failure is "unreachable"
        return StoreState("qdrant", False, None, f"{url} unreachable: {exc}")
    if collection not in names:
        present = ", ".join(names) or "none"
        return StoreState(
            "qdrant",
            True,
            0,
            f"collection {collection!r} missing on {url} (present: {present})",
        )
    try:
        count = int(client.count(collection_name=collection, exact=True).count)
    except Exception as exc:  # noqa: BLE001
        return StoreState("qdrant", False, None, f"{url}: count failed: {exc}")
    return StoreState("qdrant", True, count, f"collection {collection!r} on {url}")


def probe_neo4j(
    uri: str, user: str, password: str, *, timeout: float = PROBE_TIMEOUT_SECONDS
) -> StoreState:
    """Report the graph node count, or an explicit empty/unreachable state."""
    if not password:
        return StoreState("neo4j", False, None, f"{uri}: NEO4J_PASSWORD is not set (no auth attempted)")
    driver = None
    try:
        driver = _neo4j_driver(uri, user, password, timeout)
        with driver.session() as session:
            record = session.run("MATCH (n) RETURN count(n) AS total").single()
        count = int(record["total"]) if record is not None else 0
    except Exception as exc:  # noqa: BLE001
        return StoreState("neo4j", False, None, f"{uri} unreachable: {exc}")
    finally:
        if driver is not None:
            try:
                driver.close()
            except Exception:  # noqa: BLE001  closing must never mask the verdict
                pass
    return StoreState("neo4j", True, count, f"graph on {uri}")


def build_plan(
    *,
    repo_dir: str,
    qdrant_url: str,
    collection: str,
    python: str | None = None,
) -> tuple[Step, ...]:
    """Return the two existing CLIs to chain, with the store target pinned."""
    exe = python or sys.executable
    return (
        Step(
            name="index-qdrant",
            argv=(exe, "-m", "acis.knowledge.rag.retriever", "--index"),
            purpose="embed the built-in RAG documents into the Qdrant collection",
            env={"QDRANT_URL": qdrant_url, "QDRANT_COLLECTION": collection},
        ),
        Step(
            name="import-agrikg",
            argv=(
                exe,
                "-m",
                "scripts.import_agrikg",
                "--disease-only",
                "--yes",
                "--repo-dir",
                repo_dir,
            ),
            purpose="import the AgriKG disease/pest entities into Neo4j",
        ),
    )


def format_argv(argv: Sequence[str]) -> str:
    """Render a command line the way it can be pasted into a shell."""
    return " ".join(shlex.quote(part) for part in argv)


def format_step(step: Step) -> str:
    """Render one step including the environment it pins (no secrets)."""
    env_prefix = " ".join(f"{key}={shlex.quote(value)}" for key, value in step.env.items())
    return f"{env_prefix} {format_argv(step.argv)}".strip()


def run_step(step: Step, *, cwd: str | None = None) -> int:
    """Execute one chain step, inheriting the current environment."""
    env = {**os.environ, **step.env}
    print(f"-> {step.name}: {format_argv(step.argv)}", flush=True)
    completed = subprocess.run(list(step.argv), cwd=cwd, env=env, check=False)
    return completed.returncode


def _qdrant_defaults() -> tuple[str, str]:
    """Reuse the retriever's collection/URL defaults instead of duplicating them."""
    from acis.knowledge.rag import retriever

    return retriever.DEFAULT_QDRANT_URL, retriever.DEFAULT_COLLECTION


def _qdrant_target(args: argparse.Namespace) -> tuple[str, str]:
    default_url, default_collection = _qdrant_defaults()
    url = args.qdrant_url or os.environ.get("QDRANT_URL") or default_url
    collection = args.qdrant_collection or os.environ.get("QDRANT_COLLECTION") or default_collection
    return url.strip(), collection.strip()


def _neo4j_target(args: argparse.Namespace) -> tuple[str, str]:
    uri = args.neo4j_uri or os.environ.get("NEO4J_URI") or DEFAULT_NEO4J_URI
    user = args.neo4j_user or os.environ.get("NEO4J_USER") or DEFAULT_NEO4J_USER
    return uri.strip(), user.strip()


def _probe_all(
    qdrant_url: str, collection: str, neo4j_uri: str, neo4j_user: str
) -> list[StoreState]:
    password = os.environ.get("NEO4J_PASSWORD", "").strip()
    return [
        probe_qdrant(qdrant_url, collection),
        probe_neo4j(neo4j_uri, neo4j_user, password),
    ]


def _print_states(states: Sequence[StoreState]) -> None:
    for state in states:
        if not state.reachable:
            print(f"x {state.name}: UNREACHABLE - {state.detail}")
        elif not state.ok:
            print(f"x {state.name}: EMPTY - {state.detail}")
        else:
            print(f"ok {state.name}: count={state.count} - {state.detail}")


def _print_plan(plan: Sequence[Step], *, repo_dir: Path) -> None:
    print("command plan:")
    for index, step in enumerate(plan, start=1):
        print(f"  [{index}/{len(plan)}] {step.name}: {step.purpose}")
        print(f"        {format_step(step)}")
    if not repo_dir.exists():
        print(f"  note: AgriKG checkout missing at {repo_dir} - a run would stop before importing")


def _join(names: Sequence[str]) -> str:
    return ", ".join(names)


def _verdict(states: Sequence[StoreState]) -> int:
    if any(not state.reachable for state in states):
        return EXIT_UNREACHABLE
    if any(not state.ok for state in states):
        return EXIT_EMPTY
    return EXIT_OK


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.init_datastores",
        description="Probe Qdrant/Neo4j and initialize the AgriKG datastores.",
        epilog=(
            "modes: --check (read-only report), --dry-run (probe + print plan), "
            "default/--run (probe, chain, re-probe). exit codes: 0 ok, "
            "1 precondition/step failure, 2 store unreachable, 3 store empty."
        ),
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="only report store state; never runs the chain")
    mode.add_argument("--run", action="store_true", help="run the chain (the default when no mode is given)")
    mode.add_argument("--dry-run", action="store_true", help="probe and print the commands, execute nothing")
    parser.add_argument("--qdrant-url", default=None, help="default: $QDRANT_URL, else the retriever default")
    parser.add_argument(
        "--qdrant-collection",
        default=None,
        help="collection that must exist and be non-empty (default: $QDRANT_COLLECTION)",
    )
    parser.add_argument("--neo4j-uri", default=None, help="default: $NEO4J_URI, else bolt://localhost:7687")
    parser.add_argument(
        "--neo4j-user",
        default=None,
        help="default: $NEO4J_USER, else neo4j; the password is only read from $NEO4J_PASSWORD",
    )
    parser.add_argument(
        "--repo-dir",
        default=None,
        help=f"AgriKG checkout passed to import_agrikg (default: {AGRIKG_REPO_DIR} under the repo root)",
    )
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    acis_config.load_env()  # entry point only; importing this module has no side effects

    qdrant_url, collection = _qdrant_target(args)
    neo4j_uri, neo4j_user = _neo4j_target(args)
    repo_dir = Path(args.repo_dir) if args.repo_dir else acis_config.resolve_path(AGRIKG_REPO_DIR)
    project_root = str(acis_config.project_root())

    print(f"Qdrant : {qdrant_url} (collection {collection})")
    print(f"Neo4j  : {neo4j_uri} (user {neo4j_user})")
    print(f"AgriKG : {repo_dir}")
    print()

    states = _probe_all(qdrant_url, collection, neo4j_uri, neo4j_user)
    _print_states(states)
    plan = build_plan(repo_dir=str(repo_dir), qdrant_url=qdrant_url, collection=collection)

    if args.check:
        return _verdict(states)

    if args.dry_run:
        print()
        _print_plan(plan, repo_dir=repo_dir)
        return _verdict(states)

    print()
    unreachable = [state.name for state in states if not state.reachable]
    if unreachable:
        print(f"ERROR: {_join(unreachable)} unreachable - refusing to index/import.")
        print("       fix the connection (or the credentials) and re-run.")
        return EXIT_UNREACHABLE
    if not repo_dir.exists():
        print(f"ERROR: AgriKG checkout not found at {repo_dir} - cannot import the graph.")
        return EXIT_FAILED
    empty = [state.name for state in states if not state.ok]
    if empty:
        print(EMPTY_STORE_WARNING)
        print(f"       empty now: {_join(empty)} - the chain below re-populates it.")

    _print_plan(plan, repo_dir=repo_dir)
    print()
    for step in plan:
        code = run_step(step, cwd=project_root)
        if code != 0:
            print(f"ERROR: step {step.name!r} exited {code} - chain stopped.")
            return EXIT_FAILED

    print()
    print("re-probing after the chain:")
    final = _probe_all(qdrant_url, collection, neo4j_uri, neo4j_user)
    _print_states(final)
    verdict = _verdict(final)
    if verdict != EXIT_OK:
        print()
        print(f"ERROR: chain finished but the stores are still not ready (exit {verdict}).")
    return verdict


if __name__ == "__main__":
    raise SystemExit(main())
