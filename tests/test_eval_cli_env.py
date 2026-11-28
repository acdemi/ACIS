"""Unit tests ensuring eval CLI entry points call ``load_env()`` only in ``main()``."""

from __future__ import annotations

import importlib
import sys

import pytest

from acis import config as acis_config

EVAL_CLI_MODULES = (
    "acis.evaluation.evals.smoke_eval",
    "acis.evaluation.evals.fixture_eval",
    "acis.evaluation.evals.runner",
    "acis.evaluation.evals.ablation",
    "scripts.run_challenge_evaluation",
    "scripts.run_delivery_eval",
)


@pytest.mark.parametrize("module_name", EVAL_CLI_MODULES)
def test_importing_eval_module_does_not_call_load_env(
    monkeypatch: pytest.MonkeyPatch,
    module_name: str,
) -> None:
    calls: list[object] = []
    monkeypatch.setattr(acis_config, "load_env", lambda *a, **kw: calls.append((a, kw)))
    module = importlib.import_module(module_name)
    importlib.reload(module)
    assert calls == [], f"importing {module_name} must not call load_env()"


def test_smoke_eval_main_calls_load_env(monkeypatch: pytest.MonkeyPatch) -> None:
    from acis.evaluation.evals import smoke_eval

    calls: list[int] = []
    monkeypatch.setattr(smoke_eval, "load_env", lambda *a, **kw: calls.append(1))
    monkeypatch.setattr(smoke_eval, "run_suite", lambda *a, **kw: None)
    monkeypatch.setattr(sys, "argv", ["smoke_eval"])

    smoke_eval.main()
    assert len(calls) == 1


def test_fixture_eval_main_calls_load_env(monkeypatch: pytest.MonkeyPatch) -> None:
    from acis.evaluation.evals import fixture_eval

    calls: list[int] = []
    monkeypatch.setattr(fixture_eval, "load_env", lambda *a, **kw: calls.append(1))
    monkeypatch.setattr(fixture_eval, "AgentOrchestrator", lambda **kw: object())
    monkeypatch.setattr(fixture_eval, "run_fixture", lambda *a, **kw: None)
    monkeypatch.setattr(fixture_eval, "FIXTURES", [])
    monkeypatch.setattr(sys, "argv", ["fixture_eval"])

    fixture_eval.main()
    assert len(calls) == 1


def test_runner_main_calls_load_env(monkeypatch: pytest.MonkeyPatch) -> None:
    from acis.evaluation.evals import runner

    calls: list[int] = []
    monkeypatch.setattr(runner, "load_env", lambda *a, **kw: calls.append(1))
    monkeypatch.setattr(runner, "run_evaluation", lambda cfg: None)
    monkeypatch.setattr(runner, "_report_run", lambda res: None)
    monkeypatch.setattr(sys, "argv", ["runner", "--max-cases", "1"])

    runner.main()
    assert len(calls) == 1


def test_ablation_main_calls_load_env(monkeypatch: pytest.MonkeyPatch) -> None:
    from acis.evaluation.evals import ablation

    calls: list[int] = []
    monkeypatch.setattr(ablation, "load_env", lambda *a, **kw: calls.append(1))
    monkeypatch.setattr(ablation, "run_ablation", lambda cfg: None)
    monkeypatch.setattr(ablation, "_report_run", lambda res: None)
    monkeypatch.setattr(sys, "argv", ["ablation", "--max-cases", "1"])

    ablation.main()
    assert len(calls) == 1


def test_challenge_eval_main_calls_load_env(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts import run_challenge_evaluation as challenge

    calls: list[int] = []
    monkeypatch.setattr(challenge, "load_env", lambda *a, **kw: calls.append(1))
    monkeypatch.setattr(challenge, "load_challenge_set", lambda *a, **kw: [])
    monkeypatch.setattr(sys, "argv", ["run_challenge_evaluation"])

    assert challenge.main() == 1
    assert len(calls) == 1


def test_delivery_eval_main_calls_load_env(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts import run_delivery_eval as delivery

    calls: list[int] = []
    monkeypatch.setattr(acis_config, "load_env", lambda *a, **kw: calls.append(1))
    monkeypatch.setattr(
        delivery,
        "run",
        lambda **kw: {
            "case_count": 0,
            "aggregate": {
                "diagnosis_accuracy": {"correct": 0, "scored": 0, "rate": 0.0},
                "top3_accuracy": {"correct": 0, "scored": 0, "rate": 0.0},
                "mean_latency_ms": 0.0,
                "p50_latency_ms": 0.0,
                "p95_latency_ms": 0.0,
            },
        },
    )
    monkeypatch.setattr(delivery, "write_reports", lambda summary, path: ("a.json", "a.md"))
    monkeypatch.setattr(sys, "argv", ["run_delivery_eval"])

    assert delivery.main() == 0
    assert len(calls) == 1
