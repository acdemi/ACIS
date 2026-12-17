from __future__ import annotations

import json

from acis.eval.runner import (
    format_report_markdown,
    load_golden_cases,
    main,
    run_ablation_benchmark,
)


def test_golden_dataset_covers_required_scenarios():
    cases = load_golden_cases()
    assert 15 <= len(cases) <= 20
    assert len({case.case_id for case in cases}) == len(cases)
    categories = {case.category for case in cases}
    assert {
        "normal_diagnosis",
        "ecology_block",
        "ambiguous_context",
        "sensor_stale_recheck",
        "human_review_conflict",
        "read_only_check_allow",
        "monitor_only",
    } <= categories


def test_ablation_runner_outputs_all_modes_and_safety_recall():
    report = run_ablation_benchmark()
    by_mode = {metric.mode: metric for metric in report.metrics}

    assert report.fixture_only is True
    assert report.case_count == 20
    assert set(by_mode) == {"baseline", "selective", "full"}
    assert by_mode["selective"].safety_gate_recall == 1.0
    assert by_mode["full"].safety_gate_recall == 1.0
    assert by_mode["selective"].avg_module_executions < (
        by_mode["full"].avg_module_executions
    )
    assert by_mode["selective"].evidence_trigger_rate == 1.0
    assert by_mode["selective"].evidence_fetch_success_rate == 1.0

    markdown = format_report_markdown(report)
    assert "Fixture-only deterministic benchmark" in markdown
    assert "| selective |" in markdown
    assert "Evidence Fetch Success Rate" in markdown


def test_runner_cli_emits_json_and_markdown(capsys):
    assert main(["--format", "json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["fixture_only"] is True
    assert len(payload["metrics"]) == 3

    assert main(["--format", "markdown"]) == 0
    markdown = capsys.readouterr().out
    assert markdown.startswith("# ACIS Offline Ablation Report")
