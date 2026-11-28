"""Tests for ``scripts/run_container_eval.py`` (no Docker daemon required)."""

from __future__ import annotations

import json

import pytest

from scripts.run_container_eval import (
    ContainerSpec,
    build_docker_argv,
    guard_hint,
    main,
    parse_inspect,
    render_env_file,
    select_env,
)

SAMPLE_INSPECT = [
    {
        "Config": {
            "Image": "agri-acis-api:1.0.0",
            "Env": [
                "PATH=/usr/local/bin:/usr/bin",
                "NEO4J_URI=bolt://neo4j:7687",
                "NEO4J_USER=neo4j",
                "NEO4J_PASSWORD=secretpw",
                "QDRANT_URL=http://qdrant:6333",
                "AGRI_AI_JUDGE_PROVIDER=rules",
                "AGRI_AI_JUDGE_API_KEY=real-key",
                "AGRI_AI_RAG_BACKEND=qdrant",
                "NO_PROXY=127.0.0.1",
                "MALFORMED",
            ],
        },
        "NetworkSettings": {"Networks": {"acis-verify2_default": {"IPAddress": "172.18.0.9"}}},
    }
]


def test_parse_inspect_extracts_image_network_and_env() -> None:
    spec = parse_inspect(SAMPLE_INSPECT)
    assert spec.image == "agri-acis-api:1.0.0"
    assert spec.network == "acis-verify2_default"
    assert spec.env["NEO4J_URI"] == "bolt://neo4j:7687"
    assert "MALFORMED" not in spec.env


def test_parse_inspect_accepts_a_single_object() -> None:
    assert parse_inspect(SAMPLE_INSPECT[0]).image == "agri-acis-api:1.0.0"


def test_parse_inspect_rejects_container_without_network() -> None:
    payload = {"Config": {"Image": "img:1"}, "NetworkSettings": {"Networks": {}}}
    with pytest.raises(ValueError, match="network"):
        parse_inspect(payload)


def test_parse_inspect_rejects_container_without_image() -> None:
    with pytest.raises(ValueError, match="Config.Image"):
        parse_inspect({"Config": {}, "NetworkSettings": {"Networks": {"n": {}}}})


def test_select_env_keeps_store_variables_and_drops_api_secret() -> None:
    env = select_env(parse_inspect(SAMPLE_INSPECT).env)
    assert env["NEO4J_PASSWORD"] == "secretpw"
    assert env["QDRANT_URL"] == "http://qdrant:6333"
    assert env["AGRI_AI_JUDGE_API_KEY"] == ""
    assert "PATH" not in env


def test_select_env_forces_rules_judge_and_blank_proxy() -> None:
    env = select_env({"AGRI_AI_JUDGE_PROVIDER": "deepseek", "NO_PROXY": "[::1]", "no_proxy": "[::1]"})
    assert env["AGRI_AI_JUDGE_PROVIDER"] == "rules"
    assert env["NO_PROXY"] == ""
    assert env["no_proxy"] == ""
    assert env["PYTHONPATH"] == "/app"


def test_select_env_applies_extras_last() -> None:
    env = select_env({"AGRI_AI_KG_BACKEND": "auto"}, {"AGRI_AI_KG_BACKEND": "neo4j"})
    assert env["AGRI_AI_KG_BACKEND"] == "neo4j"


def test_render_env_file_preserves_blank_values() -> None:
    rendered = render_env_file({"NO_PROXY": "", "QDRANT_URL": "http://qdrant:6333"})
    assert rendered == "NO_PROXY=\nQDRANT_URL=http://qdrant:6333\n"


def test_build_docker_argv_mounts_repo_and_wraps_command(tmp_path) -> None:
    spec = ContainerSpec(image="img:1", network="net", env={})
    repo = tmp_path / "repo"
    argv = build_docker_argv(
        spec=spec,
        repo=repo,
        env_file=tmp_path / "env.txt",
        command=("python", "-m", "acis.evaluation.evals.runner", "--seed", "7"),
    )
    assert argv[:4] == ["docker", "run", "--rm", "--network"]
    assert f"{repo}:/app" in argv
    assert argv[argv.index("-w") + 1] == "/app"
    assert argv[-3:] == ["img:1", "-lc", "python -m acis.evaluation.evals.runner --seed 7"]


def test_guard_hint_names_the_next_command() -> None:
    assert "init_datastores --run" in guard_hint(3)
    assert "unreachable" in guard_hint(2)
    assert guard_hint(0) == ""


def test_main_without_command_returns_failure(capsys) -> None:
    assert main([]) == 1
    assert "no command given" in capsys.readouterr().err


def test_main_aborts_before_the_command_when_guard_reports_empty(monkeypatch, capsys) -> None:
    calls = []

    def fake_inspect(template: str) -> ContainerSpec:
        return ContainerSpec(image="img:1", network="net", env={"QDRANT_URL": "http://qdrant:6333"})

    def fake_exec(argv, *, dry_run: bool) -> int:
        calls.append(argv)
        return 3

    monkeypatch.setattr("scripts.run_container_eval._inspect", fake_inspect)
    monkeypatch.setattr("scripts.run_container_eval._exec", fake_exec)
    code = main(["--", "python", "-m", "acis.evaluation.evals.runner"])
    assert code == 3
    assert len(calls) == 1
    assert "scripts.init_datastores --check" in calls[0][-1]
    assert "init_datastores --run" in capsys.readouterr().err


def test_main_runs_the_command_once_the_guard_passes(monkeypatch) -> None:
    calls = []

    def fake_inspect(template: str) -> ContainerSpec:
        return ContainerSpec(image="img:1", network="net", env={})

    def fake_exec(argv, *, dry_run: bool) -> int:
        calls.append(argv)
        return 0 if "init_datastores" in argv[-1] else 7

    monkeypatch.setattr("scripts.run_container_eval._inspect", fake_inspect)
    monkeypatch.setattr("scripts.run_container_eval._exec", fake_exec)
    code = main(["--set", "AGRI_AI_KG_BACKEND=neo4j", "--", "python", "-m", "acis.evaluation.evals.runner", "--seed", "7"])
    assert code == 7
    assert len(calls) == 2
    assert "--seed 7" in calls[1][-1]


def test_main_can_skip_the_guard(monkeypatch) -> None:
    calls = []

    def fake_inspect(template: str) -> ContainerSpec:
        return ContainerSpec(image="img:1", network="net", env={})

    def fake_exec(argv, *, dry_run: bool) -> int:
        calls.append(argv)
        return 0

    monkeypatch.setattr("scripts.run_container_eval._inspect", fake_inspect)
    monkeypatch.setattr("scripts.run_container_eval._exec", fake_exec)
    assert main(["--no-guard", "--", "python", "-c", "print(1)"]) == 0
    assert len(calls) == 1


def test_main_reports_an_uninspectable_template(monkeypatch, capsys) -> None:
    def boom(template: str) -> ContainerSpec:
        raise ValueError("no such container")

    monkeypatch.setattr("scripts.run_container_eval._inspect", boom)
    assert main(["--", "python", "-c", "print(1)"]) == 1
    assert "no such container" in capsys.readouterr().err

def test_inspect_json_replaces_the_docker_query(monkeypatch, tmp_path, capsys) -> None:
    saved = tmp_path / "inspect.json"
    saved.write_text(json.dumps(SAMPLE_INSPECT), encoding="utf-8")
    calls = []

    def boom(template: str) -> ContainerSpec:
        raise AssertionError("docker must not be queried when --inspect-json is given")

    def fake_exec(argv, *, dry_run: bool) -> int:
        calls.append(argv)
        return 0

    monkeypatch.setattr("scripts.run_container_eval._inspect", boom)
    monkeypatch.setattr("scripts.run_container_eval._exec", fake_exec)
    code = main(["--inspect-json", str(saved), "--no-guard", "--", "python", "-c", "print(1)"])
    assert code == 0
    assert calls[0][calls[0].index("--network") + 1] == "acis-verify2_default"


def test_env_file_out_is_kept_and_holds_the_selected_env(monkeypatch, tmp_path) -> None:
    saved = tmp_path / "inspect.json"
    saved.write_text(json.dumps(SAMPLE_INSPECT), encoding="utf-8")
    out = tmp_path / "state" / "env.txt"
    monkeypatch.setattr("scripts.run_container_eval._exec", lambda argv, *, dry_run: 0)
    assert main(["--inspect-json", str(saved), "--env-file-out", str(out), "--no-guard", "--", "true"]) == 0
    rendered = out.read_text(encoding="utf-8")
    assert "NEO4J_URI=bolt://neo4j:7687" in rendered
    assert "AGRI_AI_JUDGE_API_KEY=\n" in rendered
    assert "real-key" not in rendered
