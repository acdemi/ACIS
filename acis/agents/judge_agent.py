"""JudgeAgent - 最终裁决层（规则 + DeepSeek）

ACIS 2.0 增强：
- 反事实一致性审查：利用各专家 Agent 提出的 counterfactual（替代诊断 + 排除理由）。
- 集体忽略检测：若 KG 中存在某病害但所有专家(含反事实)均未提及，视为集体忽略，
  争议分 +0.2 并适度下调置信度。
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any

from acis.core.decision import decision_text as _decision_text
from acis.core.decision import is_abstention as _is_abstention
from acis.core.facts import FactView
from acis.core.types import (
    ActionCode,
    AgentOutput,
    DebateResult,
    DecisionOutput,
    FactCode,
    FactSeverity,
    FactStatus,
    RequestContext,
    StructuredFact,
)
from acis.knowledge.kg.adapter import load_draft_triples, propose_triple, query_kg
from acis.reasoning.llm_validator import (
    CandidateSelectionStatus,
    ConstrainedJudgeOutput,
    LLMOutputRejected,
    human_review_fact_for_validation_error,
    validate_judge_output,
)
from acis.utils.confidence_calibration import (
    DecisionCalibrator,
    combine_decision_score,
    compute_decision_signals,
)
from acis.utils.judge_runtime import (
    JudgeRuntimeConfig,
    classify_failure,
    judge_default_headers,
    redact_error_detail,
    resolve_judge_config,
)
from acis.utils.omission import (
    apply_omission_penalty,
    omission_action,
    omission_reason,
    omission_score,
)

_logger = logging.getLogger(__name__)


class JudgeConfigurationError(ValueError):
    """Judge configuration prevents an LLM request from being attempted."""


class JudgeResponseFormatError(ValueError):
    """Provider response does not satisfy the Judge decision contract."""


#: A malformed-but-otherwise-successful response costs one extra call, not a
#: full rules fallback: the provider answered, so a single repair attempt with
#: an explicit JSON reminder recovers most format failures.
JUDGE_FORMAT_RETRY_LIMIT = 1
FORMAT_REPAIR_HINT = (
    "上一次响应无法解析为合法 JSON 对象（{detail}）。请只输出一个 JSON 对象，"
    "字段严格为 status、selected_hypothesis_id、recommended_actions、"
    "risk_level、supporting_fact_ids、explanation。"
)


def classify_judge_failure(exc: Exception) -> str:
    """Backward-compatible alias for the shared failure classifier."""
    return classify_failure(exc)


def judge_runtime_metadata(
    config: JudgeRuntimeConfig,
    *,
    outcome: str,
    reason_code: str | None = None,
    detail: str = "",
    retry_exhausted: bool = False,
    token_usage: dict[str, int] | None = None,
    format_retries: int = 0,
) -> dict[str, Any]:
    """Build trace-safe Judge metadata without credentials or headers."""
    metadata: dict[str, Any] = {
        "outcome": outcome,
        "judge_mode": "deepseek" if outcome == "success" else "rules",
        **config.public_metadata(),
        "retry_exhausted": retry_exhausted,
        "format_retries": format_retries,
    }
    if reason_code:
        metadata["fallback_reason_code"] = reason_code
        metadata["fallback_detail"] = redact_error_detail(
            detail, api_key=config.api_key
        )
    if token_usage is not None:
        metadata["token_usage"] = dict(token_usage)
    return metadata


def _attach_judge_runtime(decision: DecisionOutput, metadata: dict[str, Any]) -> None:
    """Store runtime observability inside the existing additive analysis dict."""
    decision.judge_analysis["judge_runtime"] = metadata

class JudgeAgent:
    def __init__(self, use_llm: bool = False):
        self.use_llm = use_llm
        self.calibrator = self._load_calibrator()
        self.decision_calibrator = self._load_decision_calibrator()

    @staticmethod
    def _load_decision_calibrator():
        try:
            return DecisionCalibrator()
        except Exception:  # noqa: BLE001 - optional calibrator fallback
            class _Passthrough:
                enabled = False
                def calibrate(self, score):
                    return float(score)
                def status(self):
                    return {"enabled": False, "note": "decision calibrator unavailable"}
            return _Passthrough()

    @staticmethod
    def _load_calibrator():
        try:
            from acis.utils.confidence_calibration import Calibrator
            return Calibrator()
        except Exception:  # noqa: BLE001 - optional calibrator fallback
            class _Passthrough:
                enabled = False
                def calibrate(self, agent, raw):
                    return float(raw)
                def status(self):
                    return {"enabled": False, "note": "calibrator unavailable, passthrough"}
            return _Passthrough()

    def run(self, context: RequestContext, outputs: list[AgentOutput], debate: DebateResult, debate_round: int = 1) -> DecisionOutput:
        kg_output = next((output for output in outputs if output.agent == "知识图谱"), None)
        kg = (
            (kg_output.evidence or {}).get("knowledge_graph")
            if kg_output is not None
            else None
        ) or query_kg(context.crop, context.query)
        runtime = resolve_judge_config()
        if self.use_llm:
            format_retries = 0
            failure: Exception | None = None
            while True:
                repair_hint = (
                    FORMAT_REPAIR_HINT.format(detail=failure)
                    if isinstance(failure, JudgeResponseFormatError)
                    else None
                )
                try:
                    decision = self._run_llm_judge(
                        context,
                        outputs,
                        debate,
                        kg,
                        debate_round,
                        runtime=runtime,
                        repair_hint=repair_hint,
                    )
                except JudgeResponseFormatError as exc:
                    if format_retries >= JUDGE_FORMAT_RETRY_LIMIT:
                        failure = exc
                        break
                    format_retries += 1
                    failure = exc
                    _logger.warning(
                        "Judge response format error, retrying: attempt=%s detail=%s",
                        format_retries,
                        redact_error_detail(exc, api_key=runtime.api_key),
                    )
                    continue
                except Exception as exc:  # noqa: BLE001 - single Judge fallback boundary
                    failure = exc
                    break
                if format_retries:
                    recovered = decision.judge_analysis.setdefault("judge_runtime", {})
                    recovered.setdefault("format_retries", format_retries)
                return self._enforce_abstention(decision, context, outputs)
            assert failure is not None
            return self._fallback_to_rules(
                context,
                outputs,
                debate,
                kg,
                debate_round,
                runtime=runtime,
                failure=failure,
                format_retries=format_retries,
            )
        decision = self._run_rule_judge(context, outputs, debate, kg, debate_round)
        _attach_judge_runtime(
            decision,
            judge_runtime_metadata(
                runtime,
                outcome="rules",
                reason_code="disabled_by_configuration",
                detail="JudgeAgent(use_llm=False)",
            ),
        )
        return self._enforce_abstention(decision, context, outputs)

    @staticmethod
    def _enforce_abstention(
        decision: DecisionOutput,
        context: RequestContext,
        outputs: list[AgentOutput],
    ) -> DecisionOutput:
        if context.intent != "diagnose":
            return decision
        pathology = next((output for output in outputs if output.agent == "病理Agent"), None)
        if pathology is None:
            return decision
        failed = (pathology.execution or {}).get("status") == "failed"
        view = FactView(pathology.facts)
        insufficient = view.has(
            FactCode.PATHOLOGY_EVIDENCE_INSUFFICIENT,
            status=FactStatus.INSUFFICIENT,
        )
        if not failed and not insufficient:
            return decision

        decision.decision = (
            "诊断通道执行失败，暂不生成病害结论"
            if failed
            else "证据不足，暂不进行病害定性"
        )
        decision.confidence = min(decision.confidence, 0.35)
        decision.need_human_review = True
        decision.facts = JudgeAgent._merge_facts(
            decision.facts,
            [
                StructuredFact(
                    fact_id=f"judge:{context.greenhouse_id}:{FactCode.PATHOLOGY_EVIDENCE_INSUFFICIENT.value}",
                    code=FactCode.PATHOLOGY_EVIDENCE_INSUFFICIENT,
                    source="rules_judge",
                    subject=context.greenhouse_id,
                    status=FactStatus.INSUFFICIENT,
                    severity=FactSeverity.WARNING,
                    value="pathology_agent_failed" if failed else "insufficient_evidence",
                    confidence=min(decision.confidence, 0.35),
                ),
                StructuredFact(
                    fact_id=f"judge:{context.greenhouse_id}:{FactCode.HUMAN_REVIEW_REQUIRED.value}",
                    code=FactCode.HUMAN_REVIEW_REQUIRED,
                    source="rules_judge",
                    subject=context.greenhouse_id,
                    status=FactStatus.CONFIRMED,
                    severity=FactSeverity.WARNING,
                    value="pathology_agent_failed" if failed else "insufficient_evidence",
                    confidence=1.0,
                ),
            ],
        )
        decision.action_plan = [
            "请补充作物品种、生育期、症状开始时间及扩展速度",
            "提供病株与健康株对比，以及叶片正反面的近距离照片",
            "补充近期温湿度、灌溉、施肥和施药记录",
        ]
        decision.judge_analysis["abstention"] = {
            "applied": True,
            "reason": "pathology_agent_failed" if failed else "insufficient_diagnostic_evidence",
            "follow_up_questions": list(decision.action_plan),
        }
        decision.reasoning_trace = (
            decision.reasoning_trace + "；" if decision.reasoning_trace else ""
        ) + "病理证据不足或诊断通道失败，Judge 选择弃权并请求补充信息"
        if failed:
            decision.status = "degraded"
        return decision

    @staticmethod
    def _sensor_readings(outputs) -> dict[str, float]:
        sensor = next((o for o in outputs if o.agent == "传感器Agent"), None)
        if not sensor:
            return {}
        readings = sensor.evidence.get("reading", {}).get("readings", {})
        km = {"air_temperature": "temperature", "air_humidity": "humidity", "soil_moisture": "soil_moisture", "co2": "co2"}
        result = {}
        for rk, mk in km.items():
            v = readings.get(rk)
            if v is not None:
                try:
                    result[mk] = float(v)
                except (TypeError, ValueError):
                    pass
        return result

    def _kg_consistency(self, outputs, kg, sensor_readings):
        kg_diseases = list(kg.get("diseases", []))
        hard_constraints = kg.get("hard_constraints", [])
        agent_diagnoses, rule_violations, vetoed = [], [], False
        pathology = next((o for o in outputs if o.agent == "病理Agent"), None)
        if pathology:
            fact = FactView(pathology.facts).first(
                FactCode.PATHOLOGY_PRIMARY_DIAGNOSIS,
                status=FactStatus.CONFIRMED,
            )
            diagnosis = str(fact.value) if fact and fact.value is not None else ""
            matched = next((d for d in kg_diseases if d == diagnosis), None)
            kg_match = "完全匹配" if matched else ("部分匹配" if kg_diseases else "无KG数据")
            for c in hard_constraints:
                if not matched or c["disease"] != matched:
                    continue
                cur = sensor_readings.get(c["metric"])
                if cur is None:
                    continue
                if c["operator"] == ">" and cur < c["threshold"] * 0.6:
                    metric = c["metric"]
                    threshold = c["threshold"]
                    rule_violations.append(f"{matched}要求{metric}>{threshold}，当前{cur}，硬约束不满足")
                    kg_match = "冲突"
                    vetoed = True
                    break
            agent_diagnoses.append(
                {
                    "agent": pathology.agent,
                    "claim": diagnosis,
                    "kg_match": kg_match,
                    "conflict_reason": rule_violations[-1] if rule_violations else "",
                }
            )
        return {"agent_diagnoses": agent_diagnoses, "rule_violations": rule_violations, "vetoed": vetoed, "kg_diseases": kg_diseases}

    @staticmethod
    def _collective_omission(outputs, kg) -> list[str]:
        """KG 中存在、但所有专家(主诊断 + 反事实替代诊断)均未提及的病害。"""
        kg_diseases = list(kg.get("diseases", []))
        if not kg_diseases:
            return []
        view = FactView.combine(
            *(
                output.facts
                for output in outputs
                if output.layer == "专家层"
            )
        )
        mentioned = {
            str(fact.value)
            for fact in (
                *view.filter(FactCode.PATHOLOGY_PRIMARY_DIAGNOSIS),
                *view.filter(FactCode.PATHOLOGY_ALTERNATIVE_CANDIDATE),
            )
            if fact.value is not None
        }
        return [d for d in kg_diseases if d not in mentioned]

    def _omission_analysis(self, outputs, kg, consistency) -> dict[str, Any]:
        """反事实一致性 + 集体漏检分析（规则版与 LLM 版共用）。

        Phase 7A Sprint 02：结构化集体漏检 (ignored_candidates / omission_score /
        omission_reason)，按 omission_score 驱动置信度惩罚（>0.50 减 0.05，上限 0.10，不低于 0.50）。
        """
        omitted = self._collective_omission(outputs, kg)
        retrieved = list(kg.get("diseases", []))
        score = omission_score(len(omitted), len(retrieved))
        reason = omission_reason(omitted)
        action = omission_action(score)
        counterfactuals = [
            {"agent": o.agent, "alternative": (o.counterfactual or {}).get("alternative", ""),
             "rejection_reason": (o.counterfactual or {}).get("rejection_reason", "")}
            for o in outputs if o.layer == "专家层" and o.counterfactual
        ]
        return {
            "omitted_diseases": omitted,
            "penalty_applied": action["level"] == "penalize",
            "controversy_delta": action["confidence_delta"],
            "counterfactuals": counterfactuals,
            "ignored_candidates": omitted,
            "retrieved_candidates": retrieved,
            "omission_score": score,
            "omission_reason": reason,
            "omission_level": action["level"],
            "append_warning": action["append_warning"],
        }

    def _kg_evolution(self, outputs, kg, context) -> dict[str, Any]:
        """ACIS 2.0: KG 进化 -- 专家证据充分但 KG 缺失关系时提议三元组；
        可选加载未审核草稿(AGRI_AI_KG_DRAFTS_LOAD=1)，引用时注明并略降置信度。"""
        kg_diseases = set(kg.get("diseases", []))
        crop = kg.get("crop") or context.crop
        proposed: list[str] = []
        pathology = next((o for o in outputs if o.agent == "病理Agent"), None)
        if pathology:
            for d in (pathology.evidence or {}).get("possible_diseases", []):
                name = d.get("name", "")
                score = d.get("match_score", 0)
                if name and name not in kg_diseases and score > 0:
                    conf = min(0.9, 0.45 + score * 0.08)
                    rec = propose_triple(crop, "易感", name, conf, f"病理Agent匹配度{score}，KG中缺失")
                    if rec:
                        proposed.append(name)
        drafts: list[dict[str, Any]] = []
        used_drafts = False
        if os.environ.get("AGRI_AI_KG_DRAFTS_LOAD", "0") in {"1", "true", "True"}:
            drafts = [t for t in load_draft_triples() if t.get("subject") == crop]
            used_drafts = bool(drafts)
        return {"proposed": proposed, "drafts": drafts, "used_drafts": used_drafts}

    def _run_rule_judge(self, context, outputs, debate, kg, debate_round=1):
        expert = [o for o in outputs if o.layer == "专家层"]
        # ACIS 2.0: 校准各专家置信度后再融合
        cal_conf = [self.calibrator.calibrate(o.agent, o.confidence) for o in expert]
        weighted_total = sum(cal_conf) or 1.0
        confidence = round(min(0.92, max(0.25, sum(c * c for c in cal_conf) / weighted_total)), 2)
        sensor_readings = self._sensor_readings(outputs)
        consistency = self._kg_consistency(outputs, kg, sensor_readings)
        meteorology = next((o for o in outputs if o.agent == "气象Agent"), None)
        cultivation = next((o for o in outputs if o.agent == "栽培Agent"), None)
        upstream = FactView.combine(*(output.facts for output in outputs))
        pathology_fact = upstream.first(
            FactCode.PATHOLOGY_PRIMARY_DIAGNOSIS, status=FactStatus.CONFIRMED
        )
        pathology_insufficient = upstream.has(
            FactCode.PATHOLOGY_EVIDENCE_INSUFFICIENT,
            status=FactStatus.INSUFFICIENT,
        )
        meteorology_action = next(
            (
                fact
                for fact in upstream.filter(
                    FactCode.ACTION_RECOMMENDED, source="meteorology_agent"
                )
                if fact.recommended_action == ActionCode.IRRIGATION
            ),
            None,
        )
        vetoed = consistency["vetoed"]
        if context.intent == "irrigate" and meteorology:
            decision = meteorology.claim
        elif (
            context.intent == "diagnose"
            and pathology_fact is not None
            and not pathology_insufficient
            and vetoed
        ):
            decision = (
                f"待复核诊断：病理判断首选：{pathology_fact.value}"
                "（与环境硬约束冲突，需人工复核）"
            )
        elif pathology_fact is not None and not pathology_insufficient and not vetoed:
            decision = f"病理判断首选：{pathology_fact.value}"
        elif cultivation:
            decision = cultivation.claim
        else:
            decision = "继续采集证据后再决策"
        if vetoed:
            confidence = round(min(confidence, 0.6), 2)
        omission = self._omission_analysis(outputs, kg, consistency)
        confidence = apply_omission_penalty(confidence, omission["omission_score"])
        kg_evo = self._kg_evolution(outputs, kg, context)
        if kg_evo["used_drafts"]:
            confidence = round(max(0.25, confidence - 0.03), 2)
        action_plan = []
        for o in outputs:
            for r in o.recommendations:
                if r not in action_plan:
                    action_plan.append(r)
        if debate.missing_evidence:
            action_plan.append("补充叶片近景图像，提升视觉和病理交叉验证置信度")
        if debate.conflicts:
            action_plan.append("存在策略冲突时，以病害风险控制优先，再安排水肥作业")
        if consistency["rule_violations"]:
            action_plan.append("当前环境与首选诊断的KG硬约束冲突，建议复核传感器数据并人工确认")
        if omission["append_warning"]:
            action_plan.append("存在集体忽略风险，建议补充检索KG中未覆盖病害并人工复核")
        need_human_review = bool(vetoed or debate.conflicts or confidence < 0.5 or debate.critic.get("escalate"))
        decision_facts = self._decision_facts(
            context=context,
            sensor_readings=sensor_readings,
            pathology_fact=pathology_fact,
            pathology_insufficient=pathology_insufficient,
            meteorology_action=meteorology_action,
            vetoed=vetoed,
            need_human_review=need_human_review,
            confidence=confidence,
        )
        kg_join = "、".join(consistency["kg_diseases"]) or "无"
        trace_parts = [f"KG参照疾病：{kg_join}"]
        if consistency["rule_violations"]:
            trace_parts.append("硬约束否决：" + "；".join(consistency["rule_violations"]))
        else:
            trace_parts.append("未触发KG硬约束否决")
        trace_parts.append(f"风险等级={debate.risk_level}，置信度={confidence}")
        if debate.critic.get("triggered"):
            trace_parts.append("Critic反驳：" + debate.critic.get("resolution", ""))
        if omission["append_warning"]:
            omitted_join = "、".join(omission["ignored_candidates"]) or "无"
            score_pct = format(omission["omission_score"], ".0%")
            trace_parts.append(f"集体漏检预警：KG中存在专家均未考虑的病害--{omitted_join}（漏检比例 {score_pct}）")
        if kg_evo["used_drafts"]:
            n_drafts = len(kg_evo["drafts"])
            trace_parts.append(f"基于未审核知识：引用{n_drafts}条草稿三元组，置信度略降")
        if kg_evo["proposed"]:
            n_prop = len(kg_evo["proposed"])
            proposed_join = "、".join(kg_evo["proposed"])
            trace_parts.append(f"KG进化：提议{n_prop}条缺失三元组--{proposed_join}")
        if debate_round >= 2:
            r2 = next((o for o in outputs if o.agent == "病理Agent" and (o.evidence or {}).get("rebuttal_round") == 2), None)
            r1 = next((o for o in outputs if o.agent == "病理Agent" and (o.evidence or {}).get("rebuttal_round") != 2), None)
            if r2 and r1:
                cmp_note = "第二轮病理意见与首轮一致" if r2.claim == r1.claim else f"第二轮病理意见调整为{r2.claim}"
            else:
                cmp_note = "已结合第二轮辩论上下文"
            trace_parts.append(f"第二轮辩论后裁决：{cmp_note}")
        summary = f"Orchestrator 已完成 {context.greenhouse_id}/{context.crop} 的{context.intent} 工作流：{decision}。风险等级：{debate.risk_level}。"
        if debate_round >= 2:
            summary = f"【第二轮辩论后裁决】{summary}"
        return DecisionOutput(
            summary=summary,
            decision=decision,
            confidence=confidence,
            risk_level=debate.risk_level,
            action_plan=action_plan[:6],
            debate=debate,
            traces=outputs,
            judge_mode="rules",
            need_human_review=need_human_review,
            reasoning_trace="；".join(trace_parts),
            judge_analysis={
                "kg": {
                    "diseases": consistency["kg_diseases"],
                    "triples": kg.get("triples", []),
                    "rules": kg.get("rules", []),
                    "hard_constraints": kg.get("hard_constraints", []),
                    "backend": kg.get("backend", "memory"),
                    "neo4j_connected": kg.get("neo4j_connected", False),
                    "error": kg.get("error"),
                },
                "consistency": consistency,
                "sensor_readings": sensor_readings,
                "critic": debate.critic,
                "collective_omission": omission,
                "kg_evolution": kg_evo,
                "calibration": self.calibrator.status(),
            },
            facts=decision_facts,
        )

    @staticmethod
    def _merge_facts(*groups: list[StructuredFact]) -> list[StructuredFact]:
        merged: dict[str, StructuredFact] = {}
        for group in groups:
            for fact in group:
                merged.setdefault(fact.fact_id, fact)
        return list(merged.values())

    @staticmethod
    def _decision_facts(
        *,
        context: RequestContext,
        sensor_readings: dict[str, float],
        pathology_fact: StructuredFact | None,
        pathology_insufficient: bool,
        meteorology_action: StructuredFact | None,
        vetoed: bool,
        need_human_review: bool,
        confidence: float,
    ) -> list[StructuredFact]:
        facts: list[StructuredFact] = []
        greenhouse_id = context.greenhouse_id

        def action_fact(
            action: ActionCode,
            *,
            metric: str | None = None,
            value: float | str | None = None,
            unit: str | None = None,
            threshold_result: str | None = None,
            evidence_refs: tuple[str, ...] = (),
        ) -> StructuredFact:
            return StructuredFact(
                fact_id=f"judge:{greenhouse_id}:{FactCode.ACTION_RECOMMENDED.value}:{action.value}",
                code=FactCode.ACTION_RECOMMENDED,
                source="rules_judge",
                subject=greenhouse_id,
                status=FactStatus.CONFIRMED,
                recommended_action=action,
                metric=metric,
                value=value,
                unit=unit,
                threshold_result=threshold_result,
                confidence=confidence,
                evidence_refs=evidence_refs,
            )

        if pathology_fact is not None and not pathology_insufficient:
            facts.append(
                action_fact(
                    ActionCode.SPRAY,
                    value=str(pathology_fact.value or ""),
                    evidence_refs=(pathology_fact.fact_id,),
                )
            )
        if context.intent == "irrigate" and meteorology_action is not None:
            facts.append(
                action_fact(
                    ActionCode.IRRIGATION,
                    evidence_refs=(meteorology_action.fact_id,),
                )
            )
        humidity = sensor_readings.get("humidity")
        if humidity is not None and humidity > 70.0:
            facts.append(
                action_fact(
                    ActionCode.DRAINAGE,
                    metric="relative_humidity",
                    value=humidity,
                    unit="%",
                    threshold_result="above",
                )
            )
        if vetoed:
            facts.append(
                StructuredFact(
                    fact_id=f"judge:{greenhouse_id}:{FactCode.KG_CONSTRAINT_TRIGGERED.value}",
                    code=FactCode.KG_CONSTRAINT_TRIGGERED,
                    source="rules_judge",
                    subject=greenhouse_id,
                    status=FactStatus.CONFIRMED,
                    severity=FactSeverity.CRITICAL,
                    value=True,
                    confidence=confidence,
                )
            )
        if need_human_review:
            facts.append(
                StructuredFact(
                    fact_id=f"judge:{greenhouse_id}:{FactCode.HUMAN_REVIEW_REQUIRED.value}",
                    code=FactCode.HUMAN_REVIEW_REQUIRED,
                    source="rules_judge",
                    subject=greenhouse_id,
                    status=FactStatus.CONFIRMED,
                    severity=FactSeverity.WARNING,
                    value=True,
                    confidence=1.0,
                )
            )
        return facts

    def _fallback_to_rules(
        self,
        context,
        outputs,
        debate,
        kg,
        debate_round,
        *,
        runtime,
        failure: Exception,
        format_retries: int = 0,
    ) -> DecisionOutput:
        """Record why the LLM Judge was unusable, then answer with rules."""
        validation_failure = isinstance(failure, LLMOutputRejected)
        reason_code = (
            "llm_validation_failed"
            if validation_failure
            else classify_judge_failure(failure)
        )
        decision = self._run_rule_judge(context, outputs, debate, kg, debate_round)
        if validation_failure:
            assert isinstance(failure, LLMOutputRejected)
            decision.facts = self._merge_facts(
                decision.facts,
                [
                    human_review_fact_for_validation_error(
                        subject=context.greenhouse_id,
                        errors=failure.errors,
                    )
                ],
            )
        detail = redact_error_detail(failure, api_key=runtime.api_key)
        metadata = judge_runtime_metadata(
            runtime,
            outcome="fallback",
            reason_code=reason_code,
            detail=f"{type(failure).__name__}: {detail}",
            retry_exhausted=reason_code in {
                "connection_error",
                "timeout",
                "rate_limit",
                "server_error",
            },
            format_retries=format_retries,
        )
        _attach_judge_runtime(decision, metadata)
        decision.debate.missing_evidence.append(
            f"LLM Judge 不可用，已回退规则裁决 "
            f"[{reason_code}] {type(failure).__name__}: {detail}"
        )
        _logger.warning(
            "Judge fallback: code=%s provider=%s endpoint=%s model=%s "
            "sdk_max_retries=%s format_retries=%s detail=%s",
            reason_code,
            runtime.provider,
            runtime.endpoint_id,
            runtime.model,
            runtime.max_retries,
            format_retries,
            detail,
        )
        return self._enforce_abstention(decision, context, outputs)

    @staticmethod
    def _llm_candidate_sets(outputs, fb):
        fact_view = FactView.combine(
            *(output.facts for output in outputs),
            fb.facts,
        )
        hypotheses = sorted(
            {
                str(fact.value)
                for fact in (
                    *fact_view.filter(FactCode.PATHOLOGY_PRIMARY_DIAGNOSIS),
                    *fact_view.filter(FactCode.PATHOLOGY_ALTERNATIVE_CANDIDATE),
                )
                if fact.value is not None
            }
        )
        actions = set(
            FactView(fb.facts).recommended_actions()
        )
        if fact_view.has(FactCode.SENSOR_ANOMALY, status=FactStatus.ABNORMAL):
            actions.add(ActionCode.SENSOR_CHECK)
        if fact_view.has(
            FactCode.VISION_EVIDENCE_MISSING, status=FactStatus.INSUFFICIENT
        ):
            actions.add(ActionCode.SAMPLE_COLLECTION)
        if fact_view.has(FactCode.HUMAN_REVIEW_REQUIRED):
            actions.add(ActionCode.HUMAN_REVIEW)
        allowed_fact_ids = {
            fact.fact_id
            for fact in fact_view.facts
        }
        return frozenset(hypotheses), frozenset(actions), frozenset(allowed_fact_ids)

    @staticmethod
    def _constrained_decision_facts(
        *,
        subject: str,
        conflict_fallback: list[StructuredFact],
        output: ConstrainedJudgeOutput,
        supporting_confidence: float,
    ) -> list[StructuredFact]:
        facts = [
            fact
            for fact in conflict_fallback
            if not (
                fact.code == FactCode.ACTION_RECOMMENDED
                and fact.source == "rules_judge"
            )
        ]
        for action in output.recommended_actions:
            facts.append(
                StructuredFact(
                    fact_id=(
                        f"llm_judge:{subject}:"
                        f"{FactCode.ACTION_RECOMMENDED.value}:{action.value}"
                    ),
                    code=FactCode.ACTION_RECOMMENDED,
                    source="llm_judge",
                    subject=subject,
                    status=FactStatus.CONFIRMED,
                    recommended_action=action,
                    confidence=supporting_confidence,
                    evidence_refs=output.supporting_fact_ids,
                )
            )
        return facts

    @staticmethod
    def _constrained_decision_text(output: ConstrainedJudgeOutput) -> str:
        if output.status == CandidateSelectionStatus.INSUFFICIENT:
            return "证据不足，暂不进行病害定性"
        if output.status == CandidateSelectionStatus.UNKNOWN:
            return "无法确认候选诊断，需补充信息"
        assert output.selected_hypothesis_id is not None
        return f"病理判断首选：{output.selected_hypothesis_id}"

    def _run_llm_judge(self, context, outputs, debate, kg, debate_round=1, *, runtime=None, repair_hint=None):
        config = runtime or resolve_judge_config()
        if not config.configured:
            raise JudgeConfigurationError("未设置 Judge API Key")
        from openai import OpenAI
        outputs, memory_gate = self._gate_memory_outputs(outputs)
        fallback = self._run_rule_judge(
            context, outputs, debate, kg, debate_round
        )
        allowed_hypotheses, allowed_actions, allowed_fact_ids = (
            self._llm_candidate_sets(outputs, fallback)
        )
        payload = self._build_judge_payload(
            context,
            outputs,
            debate,
            kg,
            allowed_hypotheses=allowed_hypotheses,
            allowed_actions=allowed_actions,
            allowed_fact_ids=allowed_fact_ids,
        )
        client = OpenAI(
            api_key=config.api_key,
            base_url=config.base_url,
            timeout=config.timeout_seconds,
            max_retries=config.max_retries,
            default_headers=judge_default_headers(),
        )
        _logger.info(
            "Judge request: provider=%s endpoint=%s model=%s "
            "timeout=%ss sdk_max_retries=%s temperature=0.1",
            config.provider,
            config.endpoint_id,
            config.model,
            config.timeout_seconds,
            config.max_retries,
        )
        messages = [
            {"role": "system", "content": self._judge_system_prompt()},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ]
        if repair_hint:
            messages.append({"role": "user", "content": repair_hint})
        try:
            resp = client.chat.completions.create(model=config.model, messages=messages, temperature=0.1, response_format={"type": "json_object"})
        except Exception as exc:
            _logger.error(
                "Judge exception: type=%s code=%s provider=%s endpoint=%s model=%s",
                type(exc).__name__,
                classify_judge_failure(exc),
                config.provider,
                config.endpoint_id,
                config.model,
            )
            raise
        try:
            content = resp.choices[0].message.content
        except (AttributeError, IndexError, TypeError) as exc:
            raise JudgeResponseFormatError("响应缺少 choices[0].message.content") from exc
        if not isinstance(content, str) or not content.strip():
            raise JudgeResponseFormatError("Judge 返回了空响应")
        validation = validate_judge_output(
            content,
            allowed_hypothesis_ids=allowed_hypotheses,
            allowed_actions=allowed_actions,
            allowed_fact_ids=allowed_fact_ids,
        )
        if not validation.valid:
            raise LLMOutputRejected(validation.errors)
        constrained = validation.value
        assert isinstance(constrained, ConstrainedJudgeOutput)
        if (
            fallback.judge_analysis.get("consistency", {}).get("vetoed")
            and constrained.selected_hypothesis_id is not None
        ):
            raise LLMOutputRejected(
                ("selected hypothesis violates a KG diagnostic hard constraint",)
            )
        token_usage = self._extract_token_usage(resp)
        _logger.info(
            "Judge response: status=success provider=%s endpoint=%s model=%s usage=%s",
            config.provider,
            config.endpoint_id,
            config.model,
            token_usage,
        )
        consistency = self._sample_self_consistency(
            client,
            config,
            messages,
            constrained,
            allowed_hypotheses=allowed_hypotheses,
            allowed_actions=allowed_actions,
            allowed_fact_ids=allowed_fact_ids,
        )
        agreement = consistency.get("agreement")
        consistency_data = fallback.judge_analysis.get("consistency", {})
        signal_input = {
            "final_confidence": fallback.confidence,
            "consistency_analysis": {
                "agent_diagnoses": consistency_data.get("agent_diagnoses", []),
                "critical_conflicts": consistency_data.get("rule_violations", []),
            },
            "evidence_scores": {},
            "kg_contribution": 0,
        }
        signals = compute_decision_signals(
            signal_input,
            fallback.judge_analysis,
            debate,
            agreement,
        )
        structural_score = combine_decision_score(signals)
        if agreement is None:
            confidence = round(min(0.65, structural_score), 4)
            confidence_scored = False
        else:
            confidence = self.decision_calibrator.calibrate(structural_score)
            confidence_scored = True

        selected = constrained.status == CandidateSelectionStatus.SELECTED
        if not selected:
            confidence = min(confidence, 0.35)
        need_human_review = bool(
            fallback.need_human_review
            or not selected
            or not confidence_scored
            or constrained.risk_level == "high"
        )
        if confidence > 0.9 and (need_human_review or debate.conflicts):
            confidence = 0.9
            need_human_review = True

        decision_text = self._constrained_decision_text(constrained)
        confidence_design = {
            "self_report": fallback.confidence,
            "model_self_report": None,
            "structural_score": structural_score,
            "derived_confidence": confidence,
            "scored": confidence_scored,
            "agreement": agreement,
            "signals": signals,
            "self_consistency": consistency,
            "calibration": self.decision_calibrator.status(),
            "constrained_output": constrained.model_dump(mode="json"),
        }
        risk_level = (
            constrained.risk_level
            if constrained.risk_level != "unknown"
            else fallback.risk_level
        )
        action_plan = (
            list(fallback.action_plan)
            if selected
            else [
                "请补充作物品种、生育期和症状发生时间",
                "提供病株与健康株的近距离照片",
                "补充近期温湿度及农事记录",
            ]
        )
        subject = context.greenhouse_id or "unknown"
        decision_facts = self._constrained_decision_facts(
            subject=subject,
            conflict_fallback=list(fallback.facts),
            output=constrained,
            supporting_confidence=max(0.05, min(0.95, confidence)),
        )
        if need_human_review and not any(
            fact.code == FactCode.HUMAN_REVIEW_REQUIRED
            for fact in decision_facts
        ):
            decision_facts.append(
                StructuredFact(
                    fact_id=(
                        f"llm_judge:{subject}:"
                        f"{FactCode.HUMAN_REVIEW_REQUIRED.value}"
                    ),
                    code=FactCode.HUMAN_REVIEW_REQUIRED,
                    source="llm_judge",
                    subject=subject,
                    status=FactStatus.CONFIRMED,
                    severity=FactSeverity.WARNING,
                    value=constrained.status.value,
                    confidence=1.0,
                )
            )
        omission = fallback.judge_analysis.get("collective_omission", {})
        explanation = constrained.explanation.strip()
        summary = f"DeepSeek Judge 受控裁决：{decision_text}"
        if explanation:
            summary = f"DeepSeek Judge 受控裁决：{explanation}"
        if debate_round >= 2:
            summary = f"【第二轮辩论后裁决】{summary}"
        result = DecisionOutput(
            summary=summary,
            decision=decision_text,
            confidence=confidence,
            risk_level=risk_level,
            action_plan=action_plan[:6],
            debate=debate,
            traces=outputs,
            judge_mode="deepseek",
            need_human_review=need_human_review,
            reasoning_trace=explanation or fallback.reasoning_trace,
            judge_analysis={
                "consistency_analysis": consistency_data,
                "kg_contribution": 0,
                "kg": {
                    "diseases": kg.get("diseases", []),
                    "rules": kg.get("rules", []),
                    "backend": kg.get("backend", "memory"),
                },
                "critic": debate.critic,
                "collective_omission": omission,
                "kg_evolution": fallback.judge_analysis.get("kg_evolution", {}),
                "calibration": self.calibrator.status(),
                "confidence_design": confidence_design,
                "memory_gate": memory_gate,
            },
            token_usage=token_usage,
            facts=decision_facts,
        )
        _attach_judge_runtime(
            result,
            judge_runtime_metadata(
                config,
                outcome="success",
                token_usage=token_usage,
            ),
        )
        return result

    @staticmethod
    def _self_consistency_k() -> int:
        try:
            k = int(os.environ.get("AGRI_AI_JUDGE_SELF_CONSISTENCY_K", "3"))
        except ValueError:
            k = 3
        return max(1, min(k, 5))

    def _sample_self_consistency(
        self,
        client,
        config,
        messages,
        primary_output: ConstrainedJudgeOutput,
        *,
        allowed_hypotheses: frozenset[str],
        allowed_actions: frozenset[ActionCode],
        allowed_fact_ids: frozenset[str],
    ):
        """ADR-005: sample the Judge k times and measure decision agreement.

        Agreement across samples is the only signal in this system that has been
        shown to carry information about correctness; the other aggregate signals
        do not separate correct from wrong decisions.
        """
        k = self._self_consistency_k()
        if k <= 1:
            return {"k": 1, "agreement": None, "labels": []}
        primary_label = (
            primary_output.selected_hypothesis_id
            if primary_output.status == CandidateSelectionStatus.SELECTED
            else primary_output.status.value
        )
        labels: list[str] = []
        attempts = 0
        failures = 0
        failure_codes: dict[str, int] = {}
        # Retry transient gateway failures: a missing sample silently weakens the
        # only discriminative signal this system has.
        while len(labels) < k - 1 and attempts < (k - 1) * 3:
            attempts += 1
            try:
                resp = client.chat.completions.create(
                    model=config.model,
                    messages=messages,
                    temperature=0.7,
                    response_format={"type": "json_object"},
                )
                raw = resp.choices[0].message.content or ""
            except Exception as exc:  # noqa: BLE001 - keep sampling, count the failure
                failures += 1
                code = classify_failure(exc)
                failure_codes[code] = failure_codes.get(code, 0) + 1
                _logger.warning(
                    "Judge self-consistency sample failed: %s code=%s detail=%s",
                    type(exc).__name__,
                    code,
                    redact_error_detail(exc, api_key=config.api_key),
                )
                continue
            validation = validate_judge_output(
                raw,
                allowed_hypothesis_ids=allowed_hypotheses,
                allowed_actions=allowed_actions,
                allowed_fact_ids=allowed_fact_ids,
            )
            if not validation.valid:
                failures += 1
                code = "llm_validation_failed"
                failure_codes[code] = failure_codes.get(code, 0) + 1
                continue
            sample = validation.value
            assert isinstance(sample, ConstrainedJudgeOutput)
            label = (
                sample.selected_hypothesis_id
                if sample.status == CandidateSelectionStatus.SELECTED
                else sample.status.value
            )
            labels.append(str(label))
        if not labels:
            return {
                "k": k,
                "agreement": None,
                "labels": [],
                "primary_label": primary_label,
                "failures": failures,
                "failure_codes": failure_codes,
            }
        agreement = sum(1 for label in labels if label == primary_label) / len(labels)
        return {
            "k": k,
            "agreement": round(agreement, 4),
            "labels": labels,
            "primary_label": primary_label,
            "samples_used": len(labels),
            "failures": failures,
            "failure_codes": failure_codes,
        }

    @staticmethod
    def _gate_memory_outputs(outputs):
        """ADR-005 memory gate: drop low-confidence / no-match memory evidence.

        Memory-layer outputs (RAG, KG, case history, outcome replay) are merged
        into the Judge payload by the orchestrator.  Baseline evidence shows the
        low-confidence ones inject noise (C1 19/24 vs C2 24/24, differing only in
        memory).  Gating happens here, at aggregation, so no frozen module moves.
        """
        if os.environ.get("AGRI_AI_MEMORY_GATE", "1") in {"0", "false", "False"}:
            return list(outputs), {"enabled": False, "dropped": [], "kept": 0}
        try:
            min_conf = float(os.environ.get("AGRI_AI_MEMORY_GATE_MIN_CONF", "0.45"))
        except ValueError:
            min_conf = 0.45
        no_match = ("暂无", "未检索到", "无强匹配", "未命中")
        kept, dropped = [], []
        for output in outputs:
            layer = str(getattr(output, "layer", "") or "")
            if layer != "记忆层":
                kept.append(output)
                continue
            claim = str(getattr(output, "claim", "") or "")
            try:
                confidence = float(getattr(output, "confidence", 0.0) or 0.0)
            except (TypeError, ValueError):
                confidence = 0.0
            if confidence < min_conf or any(token in claim for token in no_match):
                dropped.append({
                    "agent": str(getattr(output, "agent", "")),
                    "confidence": round(confidence, 3),
                    "reason": "low_confidence" if confidence < min_conf else "no_match",
                })
                continue
            kept.append(output)
        return kept, {
            "enabled": True,
            "min_confidence": min_conf,
            "kept": sum(1 for o in kept if str(getattr(o, "layer", "")) == "记忆层"),
            "dropped": dropped,
        }

    @staticmethod
    def _plurality_claim(outputs):
        """Most frequent non-abstaining claim; used only to override false abstention."""
        counts = {}
        for output in outputs:
            text = _decision_text(output).strip()
            if not text or _is_abstention(output):
                continue
            counts[text[:40]] = counts.get(text[:40], 0) + 1
        if not counts:
            return ""
        return max(counts.items(), key=lambda item: item[1])[0]

    def _apply_abstention_policy(self, decision, signals, outputs):
        """ADR-005: abstention must be earned by insufficient evidence."""
        if not _is_abstention(decision):
            return decision, {"abstained": False, "overridden": False}
        sufficiency = 0.5 * float(signals.get("kg_support", 0.0)) + 0.5 * float(
            signals.get("evidence_strength", 0.0)
        )
        try:
            threshold = float(os.environ.get("AGRI_AI_ABSTAIN_MIN_SUFFICIENCY", "0.55"))
        except ValueError:
            threshold = 0.55
        detail = {
            "abstained": True,
            "overridden": False,
            "sufficiency": round(sufficiency, 4),
            "threshold": threshold,
        }
        if signals.get("conflict_count", 0) > 0 or sufficiency < threshold:
            return decision, detail
        candidate = self._plurality_claim(outputs)
        if not candidate:
            return decision, detail
        detail.update({"abstained": False, "overridden": True, "candidate": candidate})
        return candidate, detail

    def _build_judge_payload(
        self,
        context,
        outputs,
        debate,
        kg,
        *,
        allowed_hypotheses,
        allowed_actions,
        allowed_fact_ids,
    ):
        sr = self._sensor_readings(outputs)
        facts = [
            {
                "fact_id": fact.fact_id,
                "code": fact.code.value,
                "status": fact.status.value,
                "source": fact.source,
                "value": fact.value,
                "confidence": fact.confidence,
            }
            for output in outputs
            for fact in output.facts
        ]
        return {
            "现场数据": {
                "作物": context.crop,
                "温室": context.greenhouse_id,
                "意图": context.intent,
                "症状描述": context.query,
                "环境参数": sr,
            },
            "候选假设ID": sorted(allowed_hypotheses),
            "允许动作": sorted(action.value for action in allowed_actions),
            "允许事实ID": sorted(allowed_fact_ids),
            "候选事实": facts,
            "知识图谱": {
                "kg_triples": kg.get("triple_strings", []),
                "kg_rules": kg.get("rules", []),
                "diagnostic_constraints": kg.get("hard_constraints", []),
            },
            "output_schema": {
                "status": "selected | insufficient | unknown",
                "selected_hypothesis_id": "只能从候选假设ID中选择，否则为null",
                "recommended_actions": "只能从允许动作中选择",
                "risk_level": "low | medium | high | unknown",
                "supporting_fact_ids": "只能从允许事实ID中选择",
                "explanation": "纯展示解释，不参与路由或工具选择",
            },
        }

    @staticmethod
    def _judge_system_prompt() -> str:
        return (
            "你是农业决策系统中的受控 Judge。你只能从输入给出的候选假设ID、"
            "允许动作和允许事实ID中选择，不得生成任何新 ID、诊断名、动作名或工具名。"
            "证据不足时 status=insufficient；无法识别时 status=unknown，且 recommended_actions 必须为空。"
            "explanation 只用于展示，不产生执行授权。只输出严格 JSON，字段为："
            "status, selected_hypothesis_id, recommended_actions, risk_level, "
            "supporting_fact_ids, explanation。"
        )

    @staticmethod
    def _clean_string_list(v): return [str(x).strip() for x in v if str(x).strip()] if isinstance(v, list) else []
    @staticmethod
    def _clean_confidence(v, default):
        try:
            return round(min(0.95, max(0.1, float(v))), 2)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _extract_token_usage(resp: Any) -> dict[str, int] | None:
        """Extract additive token-usage observability from an LLM response.

        Returns ``None`` when usage is unavailable (rule fallback, API error,
        or the response object lacks the attribute), preserving backward
        compatibility with older traces.
        """
        try:
            usage = resp.usage
            if usage is None:
                return None
            return {
                "judge_prompt_tokens": int(usage.prompt_tokens),
                "judge_completion_tokens": int(usage.completion_tokens),
                "judge_total_tokens": int(usage.total_tokens),
            }
        except (AttributeError, TypeError, ValueError):
            return None
