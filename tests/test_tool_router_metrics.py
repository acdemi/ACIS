"""Unit tests for the tool_router routing metrics (P1-2, plan 2B)."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from acis.evaluation.evals.config import EvalConfig
from acis.evaluation.evals.metrics import aggregate_metrics, compute_trace_metrics
from acis.evaluation.evals.report import (
    AGGREGATE_CASE_ID,
    CSV_FIELDS,
    write_metrics_csv,
    write_summary_markdown,
)
from acis.observability.trace import Trace, TraceEvent

FIXED_TIME = "2026-01-01T00:00:00+00:00"


def _trace(
    *,
    requests: list | int | None = None,
    with_tool_router: bool = True,
) -> Trace:
    trace = Trace(trace_id="trace-router", timestamp=FIXED_TIME)
    trace.append(TraceEvent(stage="request", timestamp=FIXED_TIME, payload={"query": "q"}))
    if with_tool_router:
        trace.append(
            TraceEvent(
                stage="tool_router",
                timestamp=FIXED_TIME,
                payload={
                    "enabled": True,
                    "requests": requests if requests is not None else [{"tool_name": "spray_workorder"}],
                    "unresolved": [],
                },
            )
        )
    trace.append(
        TraceEvent(
            stage="metrics",
            timestamp=FIXED_TIME,
            payload={
                "planner": {"enabled": True, "required_tools": 1},
                "tool_router": {"enabled": True, "requests": 1, "unresolved": 0},
            },
        )
    )
    return trace


def test_routing_scores_compare_expected_and_actual_sets():
    row = compute_trace_metrics(
        _trace(),
        case_id="a",
        expected_tools=["spray_workorder", "sensor_verify"],
    )
    assert row.tool_router_expected == ("spray_workorder", "sensor_verify")
    assert row.tool_router_actual == ("spray_workorder",)
    assert row.tool_router_recall == pytest.approx(0.5)
    assert row.tool_router_precision == pytest.approx(1.0)
    assert row.tool_router_exact == 0.0


def test_routing_scores_exact_match():
    row = compute_trace_metrics(_trace(), case_id="a", expected_tools=["spray_workorder"])
    assert row.tool_router_recall == pytest.approx(1.0)
    assert row.tool_router_precision == pytest.approx(1.0)
    assert row.tool_router_exact == 1.0
    aggregate = aggregate_metrics([row])
    assert aggregate["tool_router_cases"] == 1
    assert aggregate["tool_router_recall"] == pytest.approx(1.0)
    assert aggregate["tool_router_precision"] == pytest.approx(1.0)
    assert aggregate["tool_router_exact"] == pytest.approx(1.0)


def test_routing_metrics_degrade_without_expected_tools():
    row = compute_trace_metrics(_trace())
    assert row.tool_router_expected == ()
    assert row.tool_router_actual == ("spray_workorder",)
    assert row.tool_router_recall is None
    assert row.tool_router_precision is None
    assert row.tool_router_exact is None
    aggregate = aggregate_metrics([row])
    assert aggregate["tool_router_cases"] == 0
    assert aggregate["tool_router_recall"] is None


def test_routing_metrics_degrade_without_tool_router_stage():
    row = compute_trace_metrics(
        _trace(with_tool_router=False),
        expected_tools=["spray_workorder"],
    )
    assert row.tool_router_actual is None
    assert row.tool_router_recall is None


def test_routing_metrics_degrade_on_legacy_request_count_payload():
    row = compute_trace_metrics(_trace(requests=1), expected_tools=["spray_workorder"])
    assert row.tool_router_actual is None
    assert row.tool_router_recall is None


def test_routing_scores_when_nothing_was_routed():
    row = compute_trace_metrics(_trace(requests=[]), expected_tools=["spray_workorder"])
    assert row.tool_router_actual == ()
    assert row.tool_router_recall == 0.0
    assert row.tool_router_precision is None
    assert row.tool_router_exact == 0.0


def test_metrics_reports_include_tool_router_columns(tmp_path: Path):
    row = compute_trace_metrics(
        _trace(),
        case_id="a",
        expected="叶霉病",
        expected_tools=["spray_workorder"],
    )
    aggregate = aggregate_metrics([row])
    csv_path = tmp_path / "metrics.csv"
    write_metrics_csv([row], aggregate, csv_path)
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = list(csv.DictReader(handle))
    assert list(reader[0].keys()) == CSV_FIELDS
    assert reader[0]["tool_router_expected"] == "spray_workorder"
    assert reader[0]["tool_router_actual"] == "spray_workorder"
    assert reader[0]["tool_router_exact"] == "1.0"
    assert reader[-1]["case_id"] == AGGREGATE_CASE_ID
    assert reader[-1]["tool_router_recall"] == "1.0"

    md_path = tmp_path / "summary.md"
    write_summary_markdown(
        aggregate,
        EvalConfig(dataset="evals.fixtures"),
        [row],
        md_path,
        generated_at="2026-01-01T00:00:00+00:00",
    )
    text = md_path.read_text(encoding="utf-8")
    assert "| tool_router_recall |" in text
    assert "| tool_router_precision |" in text
    assert "| tool_router_exact |" in text
