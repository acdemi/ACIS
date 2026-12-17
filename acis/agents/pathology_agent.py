"""PathologyAgent - 专家层 病理诊断（ACIS 2.0：内置反事实要求）"""
from __future__ import annotations

from acis.core.types import (
    AgentOutput,
    FactCode,
    FactSeverity,
    FactStatus,
    RequestContext,
    StructuredFact,
)
from acis.knowledge.rag.knowledge_base import diagnose_and_advise

# ACIS 2.0 反事实要求（等价于在专家 System Prompt 末尾追加的固定段落）：
# 【反事实要求】在给出诊断后，必须明确给出一个你认为最可能的替代诊断，
# 并详细解释你为什么排除了它。格式：替代诊断：[名称]，排除理由：[原因]。
COUNTERFACTUAL_REQUIREMENT = (
    "【反事实要求】在给出诊断后，必须明确给出一个你认为最可能的替代诊断，"
    "并详细解释你为什么排除了它。格式：替代诊断：[名称]，排除理由：[原因]。"
)


class PathologyAgent:
    name = "病理Agent"

    def run(self, context: RequestContext, sensor_output: AgentOutput) -> AgentOutput:
        readings = sensor_output.evidence.get("reading", {}).get("readings", {})
        current_conditions = {k: v for k, v in {"temperature": readings.get("air_temperature"), "humidity": readings.get("air_humidity"), "soil_moisture": readings.get("soil_moisture")}.items() if v is not None}
        diagnosis = diagnose_and_advise(context.crop, context.query, current_conditions)
        diseases = diagnosis.get("possible_diseases", [])
        facts: list[StructuredFact] = []
        if diseases:
            top = diseases[0]
            top_name = top["name"]
            claim = f"病理判断首选：{top_name}"
            confidence = min(0.9, 0.45 + top.get("match_score", 0) * 0.08)
            facts.append(
                StructuredFact(
                    fact_id=f"pathology:{context.greenhouse_id}:primary:{top_name}",
                    code=FactCode.PATHOLOGY_PRIMARY_DIAGNOSIS,
                    source="pathology_agent",
                    subject=context.greenhouse_id,
                    status=FactStatus.CONFIRMED,
                    severity=FactSeverity.WARNING,
                    value=top_name,
                    confidence=confidence,
                    display_meta={"match_score": top.get("match_score")},
                )
            )
            for candidate in diseases[1:4]:
                name = candidate.get("name")
                if not name or name == top_name:
                    continue
                facts.append(
                    StructuredFact(
                        fact_id=f"pathology:{context.greenhouse_id}:alternative:{name}",
                        code=FactCode.PATHOLOGY_ALTERNATIVE_CANDIDATE,
                        source="pathology_agent",
                        subject=context.greenhouse_id,
                        status=FactStatus.SUSPECTED,
                        value=name,
                        confidence=min(
                            0.89, 0.45 + candidate.get("match_score", 0) * 0.08
                        ),
                    )
                )
        else:
            claim = "病理证据不足，暂不进行病害定性"
            confidence = 0.2
            facts.append(
                StructuredFact(
                    fact_id=f"pathology:{context.greenhouse_id}:{FactCode.PATHOLOGY_EVIDENCE_INSUFFICIENT.value}",
                    code=FactCode.PATHOLOGY_EVIDENCE_INSUFFICIENT,
                    source="pathology_agent",
                    subject=context.greenhouse_id,
                    status=FactStatus.INSUFFICIENT,
                    severity=FactSeverity.WARNING,
                    confidence=confidence,
                )
            )
        counterfactual = self._build_counterfactual(diseases)
        warnings = list(diagnosis.get("environment_issues", []))
        if not diseases:
            warnings.append("症状信息不足，当前结论为弃权")
        return AgentOutput(
            layer="专家层",
            agent=self.name,
            claim=claim,
            confidence=confidence,
            evidence=diagnosis,
            warnings=warnings,
            recommendations=diagnosis.get("recommended_actions", []),
            counterfactual=counterfactual,
            facts=facts,
        )

    @staticmethod
    def _build_counterfactual(diseases: list[dict]) -> dict[str, str]:
        """给出最可能的替代诊断及排除理由（反事实推理）。"""
        if len(diseases) >= 2:
            top, alt = diseases[0], diseases[1]
            top_score = top.get("match_score", 0)
            alt_score = alt.get("match_score", 0)
            alt_name = alt["name"]
            alt_syms = "、".join(alt.get("matched_symptoms", [])) or "不详"
            reason = (
                f"匹配度{alt_score}低于首选{top_score}，"
                f"且{alt_name}的典型症状({alt_syms})"
                f"与现场描述重合度更低，故排除。"
            )
            return {"alternative": alt_name, "rejection_reason": reason}
        if diseases:
            return {
                "alternative": "生理性障碍或营养缺乏",
                "rejection_reason": "知识库中无其他匹配度相当的侵染性病害，但需排除缺素、药害等非侵染性因素。",
            }
        return {
            "alternative": "环境胁迫或生理性病害",
            "rejection_reason": "症状描述不足以匹配侵染性病害数据库，优先考虑温湿度逆境等生理性诱因。",
        }
