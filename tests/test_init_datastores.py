"""Unit tests for the datastore bootstrap entry point (``scripts.init_datastores``).

The chain itself is never executed here: the store probes and the step runner are
fake/monkeypatched, so the suite runs with no Qdrant, no Neo4j and no docker.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from scripts import init_datastores


@pytest.fixture(autouse=True)
def _no_dotenv(monkeypatch):
    """Never let the repo .env leak into the test process environment."""
    monkeypatch.setattr(init_datastores.acis_config, "load_env", lambda *a, **k: None)


class _FakeQdrantClient:
    def __init__(self, collections: dict[str, int]):
        self._collections = collections

    def get_collections(self):
        return SimpleNamespace(
            collections=[SimpleNamespace(name=name) for name in self._collections]
        )

    def count(self, collection_name: str, exact: bool = True):
        assert exact is True
        return SimpleNamespace(count=self._collections[collection_name])


class _FakeSession:
    def __init__(self, total: int):
        self._total = total

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def run(self, cypher: str):
        assert "count(n)" in cypher
        return SimpleNamespace(single=lambda: {"total": self._total})


class _FakeDriver:
    def __init__(self, total: int):
        self._total = total
        self.closed = False

    def session(self):
        return _FakeSession(self._total)

    def close(self):
        self.closed = True


def _healthy_qdrant(url: str, collection: str, **_kwargs) -> init_datastores.StoreState:
    return init_datastores.StoreState("qdrant", True, 11, f"collection {collection!r} on {url}")


def _healthy_neo4j(uri: str, user: str, password: str, **_kwargs) -> init_datastores.StoreState:
    return init_datastores.StoreState("neo4j", True, 102252, f"graph on {uri}")


def _empty_qdrant(url: str, collection: str, **_kwargs) -> init_datastores.StoreState:
    return init_datastores.StoreState("qdrant", True, 0, f"collection {collection!r} missing")


def _argv(*extra: str) -> list[str]:
    return [
        "--qdrant-url",
        "http://qdrant:6333",
        "--qdrant-collection",
        "agri_knowledge_v1",
        "--neo4j-uri",
        "bolt://neo4j:7687",
        *extra,
    ]


# ---------------------------------------------------------------------------
# Probes
# ---------------------------------------------------------------------------
def test_probe_qdrant_reports_point_count(monkeypatch):
    monkeypatch.setattr(
        init_datastores, "_qdrant_client", lambda url, timeout: _FakeQdrantClient({"agri": 11})
    )
    state = init_datastores.probe_qdrant("http://q:6333", "agri")
    assert (state.name, state.reachable, state.count) == ("qdrant", True, 11)
    assert state.ok is True


def test_probe_qdrant_missing_collection_is_empty(monkeypatch):
    monkeypatch.setattr(
        init_datastores, "_qdrant_client", lambda url, timeout: _FakeQdrantClient({"agri": 11})
    )
    state = init_datastores.probe_qdrant("http://q:6333", "does-not-exist")
    assert state.reachable is True
    assert state.count == 0
    assert state.ok is False
    assert "does-not-exist" in state.detail
    assert "agri" in state.detail  # tells the operator which collections do exist


def test_probe_qdrant_zero_points_is_empty(monkeypatch):
    monkeypatch.setattr(
        init_datastores, "_qdrant_client", lambda url, timeout: _FakeQdrantClient({"agri": 0})
    )
    state = init_datastores.probe_qdrant("http://q:6333", "agri")
    assert state.reachable is True
    assert state.ok is False


def test_probe_qdrant_unreachable_is_reported(monkeypatch):
    def _boom(url, timeout):
        raise RuntimeError("connection refused")

    monkeypatch.setattr(init_datastores, "_qdrant_client", _boom)
    state = init_datastores.probe_qdrant("http://q:6333", "agri")
    assert state.reachable is False
    assert state.ok is False
    assert "connection refused" in state.detail


def test_probe_neo4j_counts_nodes_and_closes_driver(monkeypatch):
    driver = _FakeDriver(102252)
    monkeypatch.setattr(init_datastores, "_neo4j_driver", lambda *a, **k: driver)
    state = init_datastores.probe_neo4j("bolt://neo4j:7687", "neo4j", "secret")
    assert (state.name, state.reachable, state.count) == ("neo4j", True, 102252)
    assert state.ok is True
    assert driver.closed is True


def test_probe_neo4j_requires_password(monkeypatch):
    def _must_not_connect(*_args, **_kwargs):
        raise AssertionError("no connection should be attempted without a password")

    monkeypatch.setattr(init_datastores, "_neo4j_driver", _must_not_connect)
    state = init_datastores.probe_neo4j("bolt://neo4j:7687", "neo4j", "")
    assert state.reachable is False
    assert "NEO4J_PASSWORD" in state.detail
    assert "secret" not in state.detail


def test_probe_neo4j_unreachable_is_reported(monkeypatch):
    def _boom(*_args, **_kwargs):
        raise OSError("failed to connect to bolt://neo4j:7687")

    monkeypatch.setattr(init_datastores, "_neo4j_driver", _boom)
    state = init_datastores.probe_neo4j("bolt://neo4j:7687", "neo4j", "secret")
    assert state.reachable is False
    assert "failed to connect" in state.detail
    assert "secret" not in state.detail


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def test_check_mode_reports_live_state_and_exits_zero(monkeypatch, capsys):
    monkeypatch.setattr(init_datastores, "probe_qdrant", _healthy_qdrant)
    monkeypatch.setattr(init_datastores, "probe_neo4j", _healthy_neo4j)
    assert init_datastores.main(_argv("--check")) == init_datastores.EXIT_OK
    out = capsys.readouterr().out
    assert "count=11" in out
    assert "count=102252" in out


def test_check_mode_fails_loudly_on_empty_store(monkeypatch, capsys):
    monkeypatch.setattr(init_datastores, "probe_qdrant", _empty_qdrant)
    monkeypatch.setattr(init_datastores, "probe_neo4j", _healthy_neo4j)
    code = init_datastores.main(_argv("--check", "--qdrant-collection", "does-not-exist"))
    assert code == init_datastores.EXIT_EMPTY
    assert "EMPTY" in capsys.readouterr().out


def test_check_mode_fails_loudly_on_unreachable_store(monkeypatch, capsys):
    def _down(url, collection, **_kwargs):
        return init_datastores.StoreState("qdrant", False, None, f"{url} unreachable: refused")

    monkeypatch.setattr(init_datastores, "probe_qdrant", _down)
    monkeypatch.setattr(init_datastores, "probe_neo4j", _healthy_neo4j)
    code = init_datastores.main(_argv("--check"))
    assert code == init_datastores.EXIT_UNREACHABLE
    assert "UNREACHABLE" in capsys.readouterr().out


def test_dry_run_prints_the_chain_and_executes_nothing(monkeypatch, capsys):
    monkeypatch.setattr(init_datastores, "probe_qdrant", _healthy_qdrant)
    monkeypatch.setattr(init_datastores, "probe_neo4j", _healthy_neo4j)

    def _must_not_run(*_args, **_kwargs):
        raise AssertionError("--dry-run must not execute the chain")

    monkeypatch.setattr(init_datastores, "run_step", _must_not_run)
    assert init_datastores.main(_argv("--dry-run")) == init_datastores.EXIT_OK
    out = capsys.readouterr().out
    assert "-m acis.knowledge.rag.retriever --index" in out
    assert "QDRANT_COLLECTION=agri_knowledge_v1" in out
    assert "-m scripts.import_agrikg --disease-only --yes" in out
    assert "--repo-dir" in out


def test_run_mode_chains_steps_then_reverifies(monkeypatch, tmp_path, capsys):
    rounds = iter([
        [_empty_qdrant("http://q:6333", "agri"), _healthy_neo4j("bolt://n:7687", "neo4j", "x")],
        [_healthy_qdrant("http://q:6333", "agri"), _healthy_neo4j("bolt://n:7687", "neo4j", "x")],
    ])
    monkeypatch.setattr(init_datastores, "_probe_all", lambda *a, **k: next(rounds))
    executed: list[str] = []
    monkeypatch.setattr(
        init_datastores,
        "run_step",
        lambda step, cwd=None: executed.append(step.name) or 0,
    )
    assert init_datastores.main(_argv("--repo-dir", str(tmp_path))) == init_datastores.EXIT_OK
    assert executed == ["index-qdrant", "import-agrikg"]
    out = capsys.readouterr().out
    assert init_datastores.EMPTY_STORE_WARNING in out


def test_run_mode_refuses_when_a_store_is_unreachable(monkeypatch, capsys):
    def _down(url, collection, **_kwargs):
        return init_datastores.StoreState("qdrant", False, None, f"{url} unreachable: refused")

    monkeypatch.setattr(init_datastores, "probe_qdrant", _down)
    monkeypatch.setattr(init_datastores, "probe_neo4j", _healthy_neo4j)

    def _must_not_run(*_args, **_kwargs):
        raise AssertionError("an unreachable store must stop the chain before it starts")

    monkeypatch.setattr(init_datastores, "run_step", _must_not_run)
    assert init_datastores.main(_argv()) == init_datastores.EXIT_UNREACHABLE
    assert "refusing to index/import" in capsys.readouterr().out


def test_run_mode_stops_on_first_failing_step(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(init_datastores, "probe_qdrant", _empty_qdrant)
    monkeypatch.setattr(init_datastores, "probe_neo4j", _healthy_neo4j)
    executed: list[str] = []

    def _fail_first(step, cwd=None):
        executed.append(step.name)
        return 0 if step.name == "index-qdrant" else 7

    monkeypatch.setattr(init_datastores, "run_step", _fail_first)
    assert init_datastores.main(_argv("--repo-dir", str(tmp_path))) == init_datastores.EXIT_FAILED
    assert executed == ["index-qdrant", "import-agrikg"]
    assert "exited 7" in capsys.readouterr().out


def test_run_mode_requires_the_agrikg_checkout(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(init_datastores, "probe_qdrant", _healthy_qdrant)
    monkeypatch.setattr(init_datastores, "probe_neo4j", _healthy_neo4j)

    def _must_not_run(*_args, **_kwargs):
        raise AssertionError("a missing AgriKG checkout must stop the chain")

    monkeypatch.setattr(init_datastores, "run_step", _must_not_run)
    missing = tmp_path / "no-such-checkout"
    assert init_datastores.main(_argv("--repo-dir", str(missing))) == init_datastores.EXIT_FAILED
    assert "checkout not found" in capsys.readouterr().out


def test_run_mode_reports_stores_still_empty_after_the_chain(monkeypatch, tmp_path, capsys):
    rounds = iter([
        [_empty_qdrant("http://q:6333", "agri"), _healthy_neo4j("bolt://n:7687", "neo4j", "x")],
        [_empty_qdrant("http://q:6333", "agri"), _healthy_neo4j("bolt://n:7687", "neo4j", "x")],
    ])
    monkeypatch.setattr(init_datastores, "_probe_all", lambda *a, **k: next(rounds))
    monkeypatch.setattr(init_datastores, "run_step", lambda step, cwd=None: 0)
    assert init_datastores.main(_argv("--repo-dir", str(tmp_path))) == init_datastores.EXIT_EMPTY
    assert "still not ready" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Plan wiring
# ---------------------------------------------------------------------------
def test_build_plan_pins_the_store_target_on_the_index_step():
    plan = init_datastores.build_plan(
        repo_dir="/app/data/Agriculture_KnowledgeGraph-master",
        qdrant_url="http://qdrant:6333",
        collection="does-not-exist",
        python="/usr/bin/python3",
    )
    assert [step.name for step in plan] == ["index-qdrant", "import-agrikg"]
    index_step, import_step = plan
    assert index_step.argv == (
        "/usr/bin/python3",
        "-m",
        "acis.knowledge.rag.retriever",
        "--index",
    )
    assert index_step.env == {
        "QDRANT_URL": "http://qdrant:6333",
        "QDRANT_COLLECTION": "does-not-exist",
    }
    assert import_step.argv[-4:] == (
        "--disease-only",
        "--yes",
        "--repo-dir",
        "/app/data/Agriculture_KnowledgeGraph-master",
    )
    rendered = init_datastores.format_step(index_step)
    assert "QDRANT_COLLECTION=does-not-exist" in rendered
    assert "acis.knowledge.rag.retriever --index" in rendered


def test_collection_override_reaches_the_probe(monkeypatch, capsys):
    seen: list[str] = []

    def _record(url, collection, **_kwargs):
        seen.append(collection)
        return init_datastores.StoreState("qdrant", True, 0, "empty")

    monkeypatch.setattr(init_datastores, "probe_qdrant", _record)
    monkeypatch.setattr(init_datastores, "probe_neo4j", _healthy_neo4j)
    init_datastores.main(_argv("--check", "--qdrant-collection", "does-not-exist"))
    assert seen == ["does-not-exist"]
    assert "does-not-exist" in capsys.readouterr().out


def test_defaults_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("QDRANT_COLLECTION", "env_collection")
    monkeypatch.setenv("QDRANT_URL", "http://env-qdrant:6333")
    monkeypatch.setenv("NEO4J_URI", "bolt://env-neo4j:7687")
    args = init_datastores._parse_args([])
    assert init_datastores._qdrant_target(args) == ("http://env-qdrant:6333", "env_collection")
    assert init_datastores._neo4j_target(args) == ("bolt://env-neo4j:7687", "neo4j")
