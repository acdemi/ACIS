"""Unit tests for the Planner MVP (Sprint 01).

Covers the deterministic rule-based path of ``Planner.plan`` and the
``ACIS_ENABLE_PLANNER`` wiring in ``planner.build_planner``. The optional
DeepSeek LLM path is not exercised here (no API key); it mirrors JudgeAgent and
falls back to rules on failure.
"""
from __future__ import annotations

from acis.core.types import AgentOutput, DebateResult, DecisionOutput  # noqa: E402
from acis.reasoning.planner import ExecutionPlan, Planner, build_planner  # noqa: E402


def _trace(agent: str, claim: str, confidence: float = 0.7) -> AgentOutput:
    return AgentOutput(layer="专家层", agent=agent, claim=claim, confidence=confidence)


def _debate(conflicts=None, missing=None, risk_level="medium") -> DebateResult:
    return DebateResult(
        consensus=[],
        conflicts=conflicts or [],
        missing_evidence=missing or [],
        risk_level=risk_level,
    )


def _decision(
    decision_text="病理判断首选：番茄灰霉病",
    risk_level="medium",
    confidence=0.7,
    need_human_review=False,
    action_plan=None,
    debate=None,
    traces=None,
    judge_analysis=None,
) -> DecisionOutput:
    return DecisionOutput(
        summary="Orchestrator 已完成 gh-a/tomato 的 diagnose 工作流",
        decision=decision_text,
        confidence=confidence,
        risk_level=risk_level,
        action_plan=action_plan or ["清除病叶并降低湿度", "喷施嘧霉胺"],
        debate=debate or _debate(),
        traces=traces or [_trace("病理Agent", decision_text)],
        judge_mode="rules",
        need_human_review=need_human_review,
        reasoning_trace="KG参照疾病：番茄灰霉病；风险等级=medium",
        judge_analysis=judge_analysis
        or {"kg": {"diseases": ["番茄灰霉病"], "rules": [], "backend": "memory"}},
    )


def test_plan_returns_execution_plan_with_required_fields():
    plan = Planner().plan(_decision())
    assert isinstance(plan, ExecutionPlan)
    for name in ("goal", "steps", "required_tools", "priority", "estimated_risk", "estimated_cost"):
        assert hasattr(plan, name), name
    assert plan.goal
    assert plan.steps
    assert plan.priority in {"low", "medium", "high"}
    assert plan.estimated_risk in {"low", "medium", "high"}
    assert plan.estimated_cost in {"low", "medium", "high"}


def test_disease_claim_requires_spray_workorder_tool():
    plan = Planner().plan(_decision(decision_text="病理判断首选：番茄灰霉病"))
    assert "spray_workorder" in plan.required_tools


def test_insufficient_evidence_excludes_spray_tool():
    plan = Planner().plan(_decision(decision_text="病理证据不足，需补充图像"))
    assert "spray_workorder" not in plan.required_tools


def test_missing_evidence_requires_image_capture():
    plan = Planner().plan(_decision(debate=_debate(missing=["缺少有效图像证据"])))
    assert "image_capture" in plan.required_tools


def test_irrigation_advice_requires_irrigation_tool():
    traces = [_trace("气象Agent", "当前土壤偏干，支持灌溉")]
    plan = Planner().plan(_decision(decision_text="建议灌溉", traces=traces))
    assert "irrigation_control" in plan.required_tools


def test_meteorology_claim_alone_does_not_dispatch_irrigation():
    traces = [
        _trace("病理Agent", "病理判断首选：番茄灰霉病"),
        _trace("气象Agent", "气象条件支持灌溉"),
    ]
    plan = Planner().plan(
        _decision(
            decision_text="病理判断首选：番茄灰霉病",
            traces=traces,
            judge_analysis={"sensor_readings": {"temperature": 29.0, "humidity": 59.7}},
        )
    )
    assert "spray_workorder" in plan.required_tools
    assert "irrigation_control" not in plan.required_tools


def test_over_wet_reading_requires_irrigation_tool():
    plan = Planner().plan(
        _decision(judge_analysis={"sensor_readings": {"temperature": 29.0, "humidity": 74.5}})
    )
    assert "irrigation_control" in plan.required_tools
    assert "spray_workorder" in plan.required_tools


def test_out_of_band_reading_requires_sensor_verify():
    plan = Planner().plan(
        _decision(judge_analysis={"sensor_readings": {"temperature": 37.0, "humidity": 47.9}})
    )
    assert "sensor_verify" in plan.required_tools


def test_in_band_reading_does_not_require_sensor_verify():
    plan = Planner().plan(
        _decision(judge_analysis={"sensor_readings": {"temperature": 29.0, "humidity": 59.7}})
    )
    assert "sensor_verify" not in plan.required_tools
    assert plan.required_tools == ["spray_workorder"]


def test_out_of_band_reading_suppresses_image_capture():
    plan = Planner().plan(
        _decision(
            debate=_debate(missing=["缺少有效图像证据"]),
            judge_analysis={"sensor_readings": {"temperature": 29.0, "humidity": 30.1}},
        )
    )
    assert "sensor_verify" in plan.required_tools
    assert "image_capture" not in plan.required_tools


def test_in_band_reading_keeps_image_capture_for_missing_evidence():
    plan = Planner().plan(
        _decision(
            debate=_debate(missing=["缺少有效图像证据"]),
            judge_analysis={"sensor_readings": {"temperature": 29.0, "humidity": 59.7}},
        )
    )
    assert "image_capture" in plan.required_tools
    assert "sensor_verify" not in plan.required_tools


def test_sensor_agent_anomaly_claim_still_requires_sensor_verify():
    plan = Planner().plan(_decision(traces=[_trace("传感器Agent", "传感器读数异常，疑似故障")]))
    assert plan.required_tools == ["sensor_verify"]


def test_human_review_raises_priority_and_risk():
    plan = Planner().plan(
        _decision(
            decision_text="请人工复核",
            need_human_review=True,
            traces=[_trace("栽培Agent", "长势正常")],
        )
    )
    assert plan.priority == "high"
    assert plan.estimated_risk == "high"
    assert plan.required_tools == ["human_review"]


def test_human_review_not_dispatched_beside_concrete_tools():
    plan = Planner().plan(_decision(need_human_review=True))
    assert plan.priority == "high"
    assert plan.estimated_risk == "high"
    assert "spray_workorder" in plan.required_tools
    assert "human_review" not in plan.required_tools


def test_low_risk_confident_decision_is_low_priority():
    plan = Planner().plan(
        _decision(risk_level="low", confidence=0.9, debate=_debate(risk_level="low"))
    )
    assert plan.priority == "low"
    assert plan.estimated_risk == "low"


def test_steps_include_action_plan_and_review_bookends():
    plan = Planner().plan(
        _decision(
            action_plan=["第一步", "第二步"],
            need_human_review=True,
            debate=_debate(missing=["缺图"]),
        )
    )
    assert plan.steps[0] == "人工复核裁决与关键证据后再执行"
    assert "第一步" in plan.steps and "第二步" in plan.steps
    assert plan.steps[-1] == "补充缺失证据并复评"


def test_no_tools_when_clean_low_risk_decision():
    plan = Planner().plan(
        _decision(
            decision_text="继续监测",
            risk_level="low",
            confidence=0.9,
            debate=_debate(risk_level="low"),
            traces=[_trace("栽培Agent", "长势正常")],
        )
    )
    assert plan.required_tools == []


def test_planner_disabled_by_default(monkeypatch):
    monkeypatch.delenv("ACIS_ENABLE_PLANNER", raising=False)
    assert build_planner() is None


def test_planner_enabled_when_env_true(monkeypatch):
    monkeypatch.setenv("ACIS_ENABLE_PLANNER", "true")
    assert isinstance(build_planner(), Planner)


def test_planner_enable_env_variants(monkeypatch):
    for value in ("1", "TRUE", "yes"):
        monkeypatch.setenv("ACIS_ENABLE_PLANNER", value)
        assert build_planner() is not None, value
    for value in ("", "false", "0", "no"):
        monkeypatch.setenv("ACIS_ENABLE_PLANNER", value)
        assert build_planner() is None, value