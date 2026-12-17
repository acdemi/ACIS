"""CultivationAgent - 专家层 栽培管理（ACIS 2.0：内置反事实要求）"""
from __future__ import annotations

from acis.core.types import (
    AgentOutput,
    FactCode,
    FactSeverity,
    FactStatus,
    RequestContext,
    StructuredFact,
)
from acis.knowledge.rag.knowledge_base import get_farming_guide

# ACIS 2.0 反事实要求
COUNTERFACTUAL_REQUIREMENT = (
    "【反事实要求】在给出诊断后，必须明确给出一个你认为最可能的替代诊断，"
    "并详细解释你为什么排除了它。格式：替代诊断：[名称]，排除理由：[原因]。"
)


class CultivationAgent:
    name = "栽培Agent"

    def run(self, context: RequestContext, sensor_output: AgentOutput) -> AgentOutput:
        guide = get_farming_guide(context.crop)
        readings = sensor_output.evidence.get("reading", {}).get("readings", {})
        recommendations, warnings = [], []
        facts: list[StructuredFact] = []
        h, t, sm = readings.get("air_humidity"), readings.get("air_temperature"), readings.get("soil_moisture")
        if h is not None and h > 80:
            warnings.append(f"棚内湿度偏高：{h}%")
            recommendations.append("加强通风排湿，避免叶面长时间结露")
            facts.append(
                StructuredFact(
                    fact_id=f"cultivation:{context.greenhouse_id}:{FactCode.ENV_HUMIDITY_HIGH.value}",
                    code=FactCode.ENV_HUMIDITY_HIGH,
                    source="cultivation_agent",
                    subject=context.greenhouse_id,
                    status=FactStatus.ABNORMAL,
                    severity=FactSeverity.WARNING,
                    metric="relative_humidity",
                    value=h,
                    unit="%",
                    threshold_result="above",
                    confidence=0.8,
                )
            )
        if t is not None and t > 30:
            warnings.append(f"棚内温度偏高：{t}℃")
            recommendations.append("中午加强遮阳或雾化降温")
            facts.append(
                StructuredFact(
                    fact_id=f"cultivation:{context.greenhouse_id}:{FactCode.ENV_TEMP_HIGH.value}",
                    code=FactCode.ENV_TEMP_HIGH,
                    source="cultivation_agent",
                    subject=context.greenhouse_id,
                    status=FactStatus.ABNORMAL,
                    severity=FactSeverity.WARNING,
                    metric="air_temperature",
                    value=t,
                    unit="°C",
                    threshold_result="above",
                    confidence=0.8,
                )
            )
        if sm is not None and sm < 35:
            warnings.append(f"土壤含水量偏低：{sm}%")
            recommendations.append("安排小水勤灌，避免一次性大水漫灌")
            facts.append(
                StructuredFact(
                    fact_id=f"cultivation:{context.greenhouse_id}:{FactCode.CULTIVATION_WATER_DEFICIT.value}",
                    code=FactCode.CULTIVATION_WATER_DEFICIT,
                    source="cultivation_agent",
                    subject=context.greenhouse_id,
                    status=FactStatus.ABNORMAL,
                    severity=FactSeverity.WARNING,
                    metric="soil_moisture",
                    value=sm,
                    unit="%",
                    threshold_result="below",
                    confidence=0.8,
                )
            )
        if not recommendations:
            recommendations.append("维持当前管理，继续监测温湿度和叶面状态")
        counterfactual = {
            "alternative": "直接采用化学药剂防治",
            "rejection_reason": "综合防治(IPM)原则下优先环境调控与栽培措施，化学防治作为后备手段，可避免抗药性上升与生态副作用。",
        }
        return AgentOutput(
            layer="专家层",
            agent=self.name,
            claim="已生成栽培管理建议",
            confidence=0.68 if "error" not in guide else 0.35,
            evidence={"guide": guide, "current_readings": readings},
            warnings=warnings,
            recommendations=recommendations,
            counterfactual=counterfactual,
            facts=facts,
        )
