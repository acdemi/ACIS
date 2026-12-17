"""Critic / 反驳轮次：debate → critic → judge 流程中的二次裁决。

冲突处理采用确定性优先：
- 规则模式（默认）依据结构化事实解决已知冲突。
- 可选 LLM 模式只能从程序提供的冲突 ID 与事实 ID 白名单中选择；非法输出、
  编造 ID 或动作建议会被确定性校验器拒绝并升级人工复核。

无冲突时为空操作，冲突-free 的运行行为完全不变。结果写入 ``DebateResult.critic``，
Judge 据此调整融合与人工复核标记，``format_decision`` 透出【Critic 反驳轮次】。
"""

from __future__ import annotations

import json
import os
from dataclasses import replace
from typing import Any

from acis.core.facts import FactView
from acis.core.types import (
    ActionCode,
    FactCode,
    FactStatus,
    StructuredFact,
)
from acis.reasoning.llm_validator import (
    CandidateSelectionStatus,
    ConstrainedCriticOutput,
    LLMOutputRejected,
    human_review_fact_for_validation_error,
    validate_critic_output,
)


def _sensor_readings(outputs: list[Any]) -> dict[str, float]:
    sensor = next((o for o in outputs if o.agent == "传感器Agent"), None)
    if sensor is None:
        return {}
    readings = sensor.evidence.get("reading", {}).get("readings", {})
    out: dict[str, float] = {}
    for key in ("air_humidity", "air_temperature", "soil_moisture", "co2"):
        value = readings.get(key)
        if value is None:
            continue
        try:
            out[key] = float(value)
        except (TypeError, ValueError):
            continue
    return out


def _agent(outputs: list[Any], name: str) -> Any | None:
    return next((o for o in outputs if o.agent == name), None)


class CriticEngine:
    """确定性 + 可选 LLM 多轮反驳引擎：冲突时降权较弱方并记录裁决；无冲突时空操作。"""

    name = "CriticAgent"

    def __init__(self, use_llm: bool = False, max_rounds: int = 2):
        self.use_llm = use_llm
        self.max_rounds = max(1, max_rounds)

    def run(
        self,
        context: Any,
        outputs: list[Any],
        debate: Any,
    ) -> tuple[list[Any], Any]:
        has_structured_conflict = any(
            fact.code == FactCode.DEBATE_CONFLICT_DETECTED
            for fact in (getattr(debate, "facts", None) or ())
        )
        if not has_structured_conflict:
            if self.use_llm:
                return outputs, replace(
                    debate,
                    critic={"triggered": False, "mode": "skipped", "outcome": "skipped", "reason": "no_conflicts"},
                )
            return outputs, debate

        if self.use_llm:
            try:
                result = self._llm_multi_round(context, outputs, debate)
                if result is not None:
                    return result
                refined, debate2 = self._rules_resolve(context, outputs, debate)
                return refined, replace(
                    debate2,
                    critic={
                        **debate2.critic,
                        "requested_mode": "llm",
                        "outcome": "fallback",
                        "fallback_reason_code": "missing_credentials",
                    },
                )
            except Exception as exc:  # LLM 失败 → 回退规则，并记录原因
                from acis.utils.judge_runtime import classify_failure, redact_error_detail

                refined, debate2 = self._rules_resolve(context, outputs, debate)
                detail = redact_error_detail(exc, api_key=os.environ.get("DEEPSEEK_API_KEY", ""))
                fallback_reason = (
                    "llm_validation_failed"
                    if isinstance(exc, LLMOutputRejected)
                    else classify_failure(exc)
                )
                if isinstance(exc, LLMOutputRejected):
                    subject = getattr(context, "greenhouse_id", None) if context else None
                    debate2 = replace(
                        debate2,
                        facts=[
                            *debate2.facts,
                            human_review_fact_for_validation_error(
                                subject=subject,
                                errors=exc.errors,
                            ),
                        ],
                    )
                return refined, replace(
                    debate2,
                    critic={
                        **debate2.critic,
                        "requested_mode": "llm",
                        "outcome": "fallback",
                        "fallback_reason_code": fallback_reason,
                        "error_type": type(exc).__name__,
                        "llm_error": detail,
                    },
                )

        return self._rules_resolve(context, outputs, debate)

    # ------------------------------------------------------------------
    # 规则模式
    # ------------------------------------------------------------------

    def _rules_resolve(self, context: Any, outputs: list[Any], debate: Any) -> tuple[list[Any], Any]:
        meteorology = _agent(outputs, "气象Agent")
        view = FactView.combine(*(output.facts for output in outputs), debate.facts)
        irrigation_fact = next(
            (
                fact
                for fact in view.filter(
                    FactCode.ACTION_RECOMMENDED, source="meteorology_agent"
                )
                if fact.recommended_action == ActionCode.IRRIGATION
            ),
            None,
        )
        disease_fact = view.first(
            FactCode.PATHOLOGY_PRIMARY_DIAGNOSIS, status=FactStatus.CONFIRMED
        )
        high_humidity_fact = view.first(
            FactCode.ENV_HUMIDITY_HIGH, status=FactStatus.ABNORMAL
        )
        low_humidity_fact = view.first(
            FactCode.ENV_HUMIDITY_LOW, status=FactStatus.ABNORMAL
        )
        irrigation_on = irrigation_fact is not None
        disease_claimed = disease_fact is not None
        intent = getattr(context, "intent", "") if context else ""
        irrigation_conflict = irrigation_on and (
            high_humidity_fact is not None or (disease_claimed and intent == "irrigate")
        )
        if irrigation_conflict:
            return self._resolve_irrigation_vs_risk(
                context,
                outputs,
                debate,
                meteorology,
                high_humidity_fact,
                disease_fact,
            )
        if disease_claimed and low_humidity_fact is not None:
            return self._resolve_disease_vs_env(
                context, outputs, debate, disease_fact, low_humidity_fact
            )

        critic = {
            "triggered": True,
            "rounds": 1,
            "mode": "rules",
            "conflict_type": "unresolved",
            "resolution": "反驳轮次无法判定胜负，建议人工复核并补充证据",
            "escalate": True,
        }
        return outputs, replace(debate, critic=critic)

    @staticmethod
    def _resolve_irrigation_vs_risk(
        context: Any,
        outputs: list[Any],
        debate: Any,
        meteorology: Any,
        high_humidity_fact: StructuredFact | None,
        disease_fact: StructuredFact | None,
    ) -> tuple[list[Any], Any]:
        reason_parts: list[str] = []
        if disease_fact is not None:
            disease_name = str(disease_fact.value or "")
            reason_parts.append(f"病理已诊断{disease_name}")
        if high_humidity_fact is not None:
            reason_parts.append(f"棚内湿度{high_humidity_fact.value}%偏高")
        reason = "；".join(reason_parts) or "病害/湿度风险优先"

        original_conf = float(meteorology.confidence) if meteorology else 0.72
        new_conf = max(0.15, round(original_conf * 0.6, 2))

        refined: list[Any] = []
        for output in outputs:
            if output.agent == "气象Agent":
                refined.append(
                    replace(
                        output,
                        confidence=new_conf,
                        warnings=list(output.warnings) + [f"Critic反驳：{reason}，灌溉建议降权"],
                        evidence={**output.evidence, "rebuttal": {"down_weighted": True, "reason": reason}},
                    )
                )
            else:
                refined.append(output)

        critic = {
            "triggered": True,
            "rounds": 1,
            "mode": "rules",
            "conflict_type": "irrigation_vs_disease_risk",
            "winner": "病理/栽培Agent（病害风险优先）",
            "loser": "气象Agent（灌溉建议）",
            "resolution": f"反驳轮次裁定：{reason}；暂缓灌溉，先控湿防病",
            "down_weighted": [{"agent": "气象Agent", "from": original_conf, "to": new_conf}],
            "escalate": False,
        }
        new_consensus = list(debate.consensus) + [critic["resolution"]]
        return refined, replace(
            debate,
            consensus=new_consensus,
            critic=critic,
            facts=[
                *debate.facts,
                CriticEngine._resolved_fact(
                    context,
                    debate,
                    conflict_type="irrigation_vs_disease_risk",
                ),
            ],
        )

    @staticmethod
    def _resolve_disease_vs_env(
        context: Any,
        outputs: list[Any],
        debate: Any,
        disease_fact: StructuredFact,
        low_humidity_fact: StructuredFact,
    ) -> tuple[list[Any], Any]:
        """高湿型病害 vs 低湿环境：环境不支持该病害高发，降权病理诊断并建议复核。"""
        disease_name = str(disease_fact.value or "")
        pathology = _agent(outputs, "病理Agent")
        original_conf = float(pathology.confidence) if pathology else disease_fact.confidence
        new_conf = max(0.15, round(original_conf * 0.55, 2))
        reason = (
            f"当前空气湿度{low_humidity_fact.value}%偏低，"
            f"不支持{disease_name}等高湿型病害高发，病理诊断降权"
        )
        refined: list[Any] = []
        for output in outputs:
            if output.agent == "病理Agent":
                refined.append(
                    replace(
                        output,
                        confidence=new_conf,
                        warnings=list(output.warnings) + [f"Critic反驳：{reason}"],
                        evidence={**output.evidence, "rebuttal": {"down_weighted": True, "reason": reason}},
                    )
                )
            else:
                refined.append(output)
        critic = {
            "triggered": True,
            "rounds": 1,
            "mode": "rules",
            "conflict_type": "disease_vs_low_humidity",
            "winner": "传感器/栽培Agent（环境数据）",
            "loser": "病理Agent（诊断存疑）",
            "resolution": f"反驳轮次裁定：{reason}；建议复核现场湿度趋势并采样送检",
            "down_weighted": [{"agent": "病理Agent", "from": original_conf, "to": new_conf}],
            "escalate": False,
        }
        new_consensus = list(debate.consensus) + [critic["resolution"]]
        return refined, replace(
            debate,
            consensus=new_consensus,
            critic=critic,
            facts=[
                *debate.facts,
                CriticEngine._resolved_fact(
                    context,
                    debate,
                    conflict_type="disease_vs_low_humidity",
                ),
            ],
        )

    @staticmethod
    def _resolved_fact(context: Any, debate: Any, *, conflict_type: str) -> StructuredFact:
        subject = getattr(context, "greenhouse_id", None) if context else None
        conflict_facts = [
            fact
            for fact in debate.facts
            if fact.code == FactCode.DEBATE_CONFLICT_DETECTED
        ]
        return StructuredFact(
            fact_id=f"critic:{subject or 'global'}:{FactCode.DEBATE_CONFLICT_RESOLVED.value}:{conflict_type}",
            code=FactCode.DEBATE_CONFLICT_RESOLVED,
            source="critic",
            subject=subject,
            status=FactStatus.CONFIRMED,
            value=conflict_type,
            evidence_refs=tuple(fact.fact_id for fact in conflict_facts),
        )

    # ------------------------------------------------------------------
    # LLM 多轮模式（DeepSeek 结构化反驳）
    # ------------------------------------------------------------------

    def _llm_multi_round(
        self,
        context: Any,
        outputs: list[Any],
        debate: Any,
    ) -> tuple[list[Any], Any] | None:
        api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
        if not api_key:
            return None

        from openai import OpenAI

        client = OpenAI(
            api_key=api_key,
            base_url=os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
        )
        model = os.environ.get("AGRI_AI_CRITIC_MODEL") or os.environ.get(
            "DEEPSEEK_MODEL", "deepseek-chat"
        )
        conflict_facts = tuple(
            fact
            for fact in debate.facts
            if fact.code == FactCode.DEBATE_CONFLICT_DETECTED
        )
        fact_ids = frozenset(
            fact.fact_id
            for output in outputs
            for fact in output.facts
        )
        allowed_conflict_ids = frozenset(fact.fact_id for fact in conflict_facts)
        payload = self._build_rebuttal_payload(
            context,
            outputs,
            debate,
            allowed_conflict_ids=allowed_conflict_ids,
            allowed_fact_ids=fact_ids,
        )
        raw = self._llm_call(client, model, payload)
        validation = validate_critic_output(
            raw,
            allowed_conflict_ids=allowed_conflict_ids,
            allowed_fact_ids=fact_ids,
        )
        if not validation.valid:
            raise LLMOutputRejected(validation.errors)
        assert isinstance(validation.value, ConstrainedCriticOutput)
        return self._apply_constrained_output(
            context,
            outputs,
            debate,
            validation.value,
            model=model,
        )

    def _llm_call(
        self,
        client: Any,
        model: str,
        payload: dict[str, Any],
    ) -> str:
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": self._rebuttal_system_prompt()},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ],
            temperature=0.1,
            response_format={"type": "json_object"},
        )
        return response.choices[0].message.content or ""

    @staticmethod
    def _build_rebuttal_payload(
        context: Any,
        outputs: list[Any],
        debate: Any,
        *,
        allowed_conflict_ids: frozenset[str],
        allowed_fact_ids: frozenset[str],
    ) -> dict[str, Any]:
        return {
            "现场": {
                "作物": getattr(context, "crop", ""),
                "温室": getattr(context, "greenhouse_id", ""),
                "意图": getattr(context, "intent", ""),
                "传感器读数": _sensor_readings(outputs),
            },
            "允许冲突ID": sorted(allowed_conflict_ids),
            "允许事实ID": sorted(allowed_fact_ids),
            "冲突事实": [
                {
                    "conflict_id": fact.fact_id,
                    "conflict_type": fact.value,
                }
                for fact in debate.facts
                if fact.code == FactCode.DEBATE_CONFLICT_DETECTED
            ],
            "候选事实": [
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
            ],
            "输出要求": {
                "status": "selected | insufficient | unknown",
                "resolved_conflict_ids": ["只能从允许冲突ID中选择"],
                "winning_fact_ids": ["只能从允许事实ID中选择"],
                "requires_human_review": "boolean",
                "rationale": "纯展示解释，不参与下游路由",
            },
        }

    @staticmethod
    def _rebuttal_system_prompt() -> str:
        return (
            "你是 Agriculture Critic。只能从输入给出的允许冲突ID和允许事实ID中选择。"
            "无法裁决时返回 insufficient 或 unknown，不得输出任何自由文本 ID、胜负方或动作。"
            "只输出 JSON，字段严格为：status, resolved_conflict_ids, winning_fact_ids, "
            "requires_human_review, rationale。"
        )

    @staticmethod
    def _apply_constrained_output(
        context: Any,
        outputs: list[Any],
        debate: Any,
        output: ConstrainedCriticOutput,
        *,
        model: str,
    ) -> tuple[list[Any], Any]:
        subject = getattr(context, "greenhouse_id", None) if context else None
        conflict_by_id = {
            fact.fact_id: fact
            for fact in debate.facts
            if fact.code == FactCode.DEBATE_CONFLICT_DETECTED
        }
        facts = list(debate.facts)
        selected = output.status == CandidateSelectionStatus.SELECTED
        critic = {
            "triggered": True,
            "mode": "llm",
            "outcome": "success",
            "model": model,
            "status": output.status.value,
            "resolved_conflict_ids": list(output.resolved_conflict_ids),
            "winning_fact_ids": list(output.winning_fact_ids),
            "requires_human_review": output.requires_human_review,
            "resolution": output.rationale,
            "escalate": not selected or output.requires_human_review,
        }
        if selected:
            resolved_types = []
            for conflict_id in output.resolved_conflict_ids:
                conflict = conflict_by_id[conflict_id]
                resolved_type = str(conflict.value)
                resolved_types.append(resolved_type)
                facts.append(
                    StructuredFact(
                        fact_id=(
                            f"llm_critic:{subject or 'global'}:"
                            f"{FactCode.DEBATE_CONFLICT_RESOLVED.value}:{resolved_type}"
                        ),
                        code=FactCode.DEBATE_CONFLICT_RESOLVED,
                        source="llm_critic",
                        subject=subject,
                        status=FactStatus.CONFIRMED,
                        value=resolved_type,
                        confidence=1.0,
                        evidence_refs=output.winning_fact_ids,
                    )
                )
            critic["resolved_conflict_types"] = resolved_types
        review_reasons = [] if selected else [f"critic_status:{output.status.value}"]
        if output.requires_human_review:
            review_reasons.append("critic_requested_human_review")
        if review_reasons:
            facts.append(
                human_review_fact_for_validation_error(
                    subject=subject,
                    errors=tuple(review_reasons),
                    source="llm_critic",
                )
            )
        new_consensus = list(debate.consensus)
        if output.rationale:
            new_consensus.append(output.rationale)
        return outputs, replace(
            debate,
            consensus=new_consensus,
            critic=critic,
            facts=facts,
        )
