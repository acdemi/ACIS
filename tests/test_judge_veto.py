"""Judge 规则兜底分支的 KG 硬约束否决回归测试（方案 A）。

覆盖：
1. intent == "diagnose" 且 pathology 有明确首选、vetoed=True 时，decision 输出
   带冲突提示的待复核诊断结论，不再跌落到 cultivation.claim；
2. intent != "diagnose" 或 pathology 为"病理证据不足"且 vetoed=True 时，保持原有兜底。
"""
from __future__ import annotations

import pytest

from acis.agents.judge_agent import JudgeAgent
from acis.core.types import (
    AgentOutput,
    DebateResult,
    FactCode,
    FactStatus,
    RequestContext,
    StructuredFact,
)

CULTIVATION_CLAIM = "已生成栽培管理建议"
PATHOLOGY_CLAIM = "叶霉病"


def _ctx(intent: str = "diagnose") -> RequestContext:
    return RequestContext(
        query="温室A番茄叶片出现黄斑，叶背有灰色霉层，如何处理？",
        greenhouse_id="gh-veto",
        crop="tomato",
        intent=intent,
    )


def _debate() -> DebateResult:
    return DebateResult(
        consensus=[], conflicts=[], missing_evidence=[], risk_level="medium", critic={}
    )


def _sensor(humidity: float) -> AgentOutput:
    return AgentOutput(
        layer="感知层",
        agent="传感器Agent",
        claim=f"air_humidity={humidity}",
        confidence=0.9,
        evidence={"reading": {"readings": {"air_humidity": humidity}}},
    )


def _pathology(claim: str) -> AgentOutput:
    if "病理证据不足" in claim:
        fact = StructuredFact(
            fact_id="pathology:insufficient",
            code=FactCode.PATHOLOGY_EVIDENCE_INSUFFICIENT,
            source="pathology_agent",
            subject="gh-veto",
            status=FactStatus.INSUFFICIENT,
            value=claim,
            confidence=0.7,
        )
    else:
        fact = StructuredFact(
            fact_id=f"pathology:{claim}",
            code=FactCode.PATHOLOGY_PRIMARY_DIAGNOSIS,
            source="pathology_agent",
            subject="gh-veto",
            status=FactStatus.CONFIRMED,
            value=claim,
            confidence=0.7,
        )
    return AgentOutput(
        layer="专家层",
        agent="病理Agent",
        claim=claim,
        confidence=0.7,
        facts=[fact],
    )


def _cultivation() -> AgentOutput:
    return AgentOutput(
        layer="专家层", agent="栽培Agent", claim=CULTIVATION_CLAIM, confidence=0.68
    )


def _kg(diseases: list[str], hard_constraints: list[dict] | None = None) -> dict:
    return {
        "diseases": diseases,
        "rules": [],
        "hard_constraints": hard_constraints or [],
        "triple_strings": [],
        "backend": "memory",
        "crop": "tomato",
    }


def _humidity_constraint() -> list[dict]:
    # 与 ce_tomato_mold_dry 同形：叶霉病要求湿度 >85.0，当前 33.3 触发硬约束否决
    return [{"disease": "叶霉病", "metric": "humidity", "operator": ">", "threshold": 85.0}]


@pytest.fixture()
def judge() -> JudgeAgent:
    agent = JudgeAgent(use_llm=False)

    class _PassthroughCalibrator:
        enabled = False

        def calibrate(self, name, raw):
            return float(raw)

        def status(self):
            return {"enabled": False, "note": "test passthrough"}

    agent.calibrator = _PassthroughCalibrator()
    agent._kg_evolution = lambda outputs, kg, context: {
        "proposed": [], "drafts": [], "used_drafts": False
    }
    return agent


def test_diagnose_with_veto_keeps_pathology_and_flags_review(judge):
    decision = judge._run_rule_judge(
        _ctx("diagnose"),
        [_sensor(33.3), _pathology(PATHOLOGY_CLAIM), _cultivation()],
        _debate(),
        _kg([PATHOLOGY_CLAIM], _humidity_constraint()),
        1,
    )

    assert decision.judge_analysis["consistency"]["vetoed"] is True
    assert "待复核诊断" in decision.decision
    assert PATHOLOGY_CLAIM in decision.decision
    assert "需人工复核" in decision.decision
    assert decision.decision != CULTIVATION_CLAIM
    assert decision.need_human_review is True
    # vetoed 的置信度降权逻辑保持不变
    assert decision.confidence <= 0.6


def test_non_diagnose_intent_with_veto_keeps_cultivation_fallback(judge):
    decision = judge._run_rule_judge(
        _ctx("advise"),
        [_sensor(33.3), _pathology(PATHOLOGY_CLAIM), _cultivation()],
        _debate(),
        _kg([PATHOLOGY_CLAIM], _humidity_constraint()),
        1,
    )

    assert decision.judge_analysis["consistency"]["vetoed"] is True
    assert decision.decision == CULTIVATION_CLAIM
    assert "待复核诊断" not in decision.decision


def test_insufficient_pathology_with_veto_keeps_cultivation_fallback(judge):
    decision = judge._run_rule_judge(
        _ctx("diagnose"),
        [_sensor(33.3), _pathology("病理证据不足，疑似叶霉病"), _cultivation()],
        _debate(),
        _kg([PATHOLOGY_CLAIM], _humidity_constraint()),
        1,
    )

    # A candidate named only in display prose is not a confirmed diagnosis and
    # therefore cannot trigger a KG veto.
    assert decision.judge_analysis["consistency"]["vetoed"] is False
    assert decision.decision == CULTIVATION_CLAIM
    assert "待复核诊断" not in decision.decision


def test_diagnose_without_veto_still_uses_pathology_claim(judge):
    decision = judge._run_rule_judge(
        _ctx("diagnose"),
        [_sensor(90.0), _pathology(PATHOLOGY_CLAIM), _cultivation()],
        _debate(),
        _kg([PATHOLOGY_CLAIM], _humidity_constraint()),
        1,
    )

    assert decision.judge_analysis["consistency"]["vetoed"] is False
    assert decision.decision == f"病理判断首选：{PATHOLOGY_CLAIM}"

