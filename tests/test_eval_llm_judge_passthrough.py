"""CLI pass-through tests for the --llm-judge flag (P1-1)."""

from __future__ import annotations

import importlib
from pathlib import Path

from acis.evaluation.evals import runner
from acis.evaluation.evals.config import EvalConfig
from acis.evaluation.evals.metrics import aggregate_metrics
from acis.evaluation.evals.report import write_summary_markdown


def test_runner_cli_defaults_to_rules_judge_and_results_dir():
    config = runner.config_from_args(runner.build_parser().parse_args([]))
    assert config.use_llm_judge is False
    assert config.output_dir == "results"
    assert config.use_langgraph is True


def test_runner_cli_llm_judge_flag_enables_llm_judge():
    config = runner.config_from_args(runner.build_parser().parse_args(["--llm-judge"]))
    assert config.use_llm_judge is True
    assert config.output_dir == "results"


def test_delivery_eval_cli_llm_judge_flag():
    module = importlib.import_module("scripts.run_delivery_eval")
    parser = module.build_parser()
    assert parser.parse_args([]).llm_judge is False
    assert parser.parse_args(["--llm-judge"]).llm_judge is True
    assert Path(parser.parse_args([]).output_dir) == (
        module.ROOT / "reports" / "delivery_eval"
    )


def test_summary_records_requested_and_actual_judge_mode(tmp_path: Path):
    aggregate = aggregate_metrics([])
    path = tmp_path / "summary.md"
    write_summary_markdown(
        aggregate,
        EvalConfig(use_llm_judge=True),
        [],
        path,
        generated_at="2026-01-01T00:00:00+00:00",
    )
    text = path.read_text(encoding="utf-8")
    assert "| llm_judge | on |" in text
    assert "- Judge Mode:" in text
