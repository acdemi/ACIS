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
