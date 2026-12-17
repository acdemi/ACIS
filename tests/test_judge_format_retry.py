"""LLM Judge format-error retry: one repair attempt, then a reasoned rules fallback."""

from __future__ import annotations

from typing import Any

import pytest

from acis.agents.judge_agent import JudgeAgent, JudgeResponseFormatError
from acis.core.orchestrator import AgentOrchestrator
from acis.core.types import DebateResult, DecisionOutput

QUERY = "温室A番茄叶片出现黄斑，叶背有灰色霉层，如何处理？"


def _recovered_decision() -> DecisionOutput:
    return DecisionOutput(
        summary="LLM judge recovered after a repair attempt",
        decision="早疫病",
        confidence=0.7,
        risk_level="medium",
        action_plan=["通风降湿"],
        debate=DebateResult(consensus=[], conflicts=[], missing_evidence=[], risk_level="medium"),
        traces=[],
        judge_mode="deepseek",
    )


def test_format_error_is_retried_once_with_a_repair_hint(monkeypatch):
    calls: list[dict[str, Any]] = []

    def _fake(_self, *args, **kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise JudgeResponseFormatError("Judge 响应不是有效 JSON")
        return _recovered_decision()

    monkeypatch.setattr(JudgeAgent, "_run_llm_judge", _fake)
    decision = AgentOrchestrator(use_langgraph=False, use_llm_judge=True).run(QUERY)

    assert len(calls) == 2
    assert calls[0]["repair_hint"] is None
    assert "selected_hypothesis_id" in calls[1]["repair_hint"]
    assert decision.judge_mode == "deepseek"
    assert decision.judge_analysis["judge_runtime"]["format_retries"] == 1


def test_format_error_twice_falls_back_to_rules_after_one_retry(monkeypatch):
    calls: list[dict[str, Any]] = []

    def _boom(_self, *args, **kwargs):
        calls.append(kwargs)
        raise JudgeResponseFormatError("缺少非空 final_diagnosis/decision")

    monkeypatch.setattr(JudgeAgent, "_run_llm_judge", _boom)
    decision = AgentOrchestrator(use_langgraph=False, use_llm_judge=True).run(QUERY)

    runtime = decision.judge_analysis["judge_runtime"]
    assert len(calls) == 2, "exactly one repair attempt, never an unbounded loop"
    assert decision.judge_mode == "rules"
    assert runtime["outcome"] == "fallback"
    assert runtime["fallback_reason_code"] == "response_format_error"
    assert runtime["format_retries"] == 1
    assert any("LLM Judge 不可用" in item for item in decision.debate.missing_evidence)


@pytest.mark.parametrize("exc", [RuntimeError("sdk exploded"), TimeoutError("timed out")])
def test_non_format_failures_are_not_retried(monkeypatch, exc):
    calls: list[dict[str, Any]] = []

    def _boom(_self, *args, **kwargs):
        calls.append(kwargs)
        raise exc

    monkeypatch.setattr(JudgeAgent, "_run_llm_judge", _boom)
    decision = AgentOrchestrator(use_langgraph=False, use_llm_judge=True).run(QUERY)

    runtime = decision.judge_analysis["judge_runtime"]
    assert len(calls) == 1
    assert decision.judge_mode == "rules"
    assert runtime["format_retries"] == 0


def test_rules_only_runs_report_zero_format_retries():
    decision = AgentOrchestrator(use_langgraph=False).run(QUERY)

    runtime = decision.judge_analysis["judge_runtime"]
    assert runtime["outcome"] == "rules"
    assert runtime["format_retries"] == 0
