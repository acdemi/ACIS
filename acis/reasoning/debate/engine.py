"""DebateEngine — structured-fact conflict detection and consensus building.

Display fields (``claim`` and ``warnings``) are never inspected here. The
engine consumes only the closed fact vocabulary from :mod:`acis.core.types`.
"""
from __future__ import annotations

from acis.core.facts import FactView
from acis.core.types import (
    ActionCode,
    AgentOutput,
    DebateResult,
    FactCode,
    FactSeverity,
    FactStatus,
    RequestContext,
    StructuredFact,
)


class DebateEngine:
    HIGH_HUMIDITY_DISEASES = ("叶霉病", "霜霉病", "褐斑病", "黑斑病", "叶斑病")

    def run(
        self,
        outputs: list[AgentOutput],
        context: RequestContext | None = None,
        multi_round: bool = False,
        history: list[DebateResult] | None = None,
    ) -> DebateResult:
        consensus: list[str] = []
        conflicts: list[str] = []
        missing_evidence: list[str] = []
        conflict_specs: list[tuple[str, tuple[str, ...]]] = []
        gap_specs: list[tuple[str, tuple[str, ...]]] = []
        if multi_round and history:
            consensus.append(
                f"【多轮辩论·第{len(history) + 1}轮】已携带前{len(history)}轮辩论上下文"
            )
            for previous in history:
                for conflict in previous.conflicts:
                    if conflict not in conflicts:
                        conflicts.append(conflict)

        view = FactView.combine(*(output.facts for output in outputs))
        disease_fact = view.first(
            FactCode.PATHOLOGY_PRIMARY_DIAGNOSIS, status=FactStatus.CONFIRMED
        )
        disease_claimed = disease_fact is not None
        irrigation_fact = next(
            (
                fact
                for fact in view.filter(FactCode.ACTION_RECOMMENDED, source="meteorology_agent")
                if fact.recommended_action == ActionCode.IRRIGATION
            ),
            None,
        )
        irrigation_advised = irrigation_fact is not None
        high_humidity_fact = view.first(
            FactCode.ENV_HUMIDITY_HIGH, status=FactStatus.ABNORMAL
        )
        low_humidity_fact = view.first(FactCode.ENV_HUMIDITY_LOW, status=FactStatus.ABNORMAL)
        intent = getattr(context, "intent", "") if context else ""

        if disease_claimed and high_humidity_fact is not None:
            consensus.append("病害症状与高湿风险互相支持，真菌性病害优先级升高")
        if disease_claimed and (
            view.has(FactCode.MEMORY_DIAGNOSIS_SUPPORT)
            or view.has(FactCode.MEMORY_CASE_CONFIRMED)
        ):
            consensus.append("病理诊断与确认记忆结论一致，诊断可信度升高")
        if irrigation_advised and high_humidity_fact is not None:
            self._add_conflict(
                conflicts,
                conflict_specs,
                "气象建议灌溉，但当前湿度风险较高，需避免加重病害风险",
                "irrigation_vs_high_humidity",
                irrigation_fact,
                high_humidity_fact,
            )
        if irrigation_advised and disease_claimed and intent == "irrigate":
            self._add_conflict(
                conflicts,
                conflict_specs,
                "已诊断真菌性病害，此时灌溉可能加重叶面湿度与病情，建议先控病后灌溉",
                "irrigation_vs_disease_risk",
                irrigation_fact,
                disease_fact,
            )
        if disease_claimed and low_humidity_fact is not None:
            disease_name = str(disease_fact.value or "")
            if any(name in disease_name for name in self.HIGH_HUMIDITY_DISEASES):
                humidity = low_humidity_fact.value
                self._add_conflict(
                    conflicts,
                    conflict_specs,
                    f"诊断{disease_name}为高湿型病害，但当前空气湿度{humidity}%偏低，环境不支持该病害高发",
                    "disease_vs_low_humidity",
                    disease_fact,
                    low_humidity_fact,
                )

        sensor_anomaly = view.first(FactCode.SENSOR_ANOMALY, status=FactStatus.ABNORMAL)
        pathology_insufficient = view.first(
            FactCode.PATHOLOGY_EVIDENCE_INSUFFICIENT, status=FactStatus.INSUFFICIENT
        )
        if sensor_anomaly is not None and pathology_insufficient is not None:
            self._add_conflict(
                conflicts,
                conflict_specs,
                "传感器检测到环境异常，但病理Agent未能确认病害，需补充图像与现场复核",
                "sensor_anomaly_vs_pathology_gap",
                sensor_anomaly,
                pathology_insufficient,
            )

        vision_missing = view.first(
            FactCode.VISION_EVIDENCE_MISSING, status=FactStatus.INSUFFICIENT
        )
        if vision_missing is not None:
            missing_evidence.append("缺少有效图像证据，视觉 Agent 未参与确认")
            gap_specs.append(("vision_evidence_missing", (vision_missing.fact_id,)))

        economy_cost = view.first(FactCode.ECONOMY_COST_HIGH)
        if economy_cost is not None:
            self._add_conflict(
                conflicts,
                conflict_specs,
                "经济 vs 技术：经济学建议暂缓高成本防治，与病理/栽培的及时防治建议存在张力",
                "economy_vs_treatment",
                economy_cost,
            )
        ecology_restriction = view.first(FactCode.ECOLOGY_SPRAY_RESTRICTED)
        if ecology_restriction is not None:
            self._add_conflict(
                conflicts,
                conflict_specs,
                "生态 vs 效率：推荐化学农药对天敌毒性高，生态Agent建议换用低毒替代方案",
                "ecology_vs_efficiency",
                ecology_restriction,
            )
        if economy_cost is not None and ecology_restriction is not None:
            consensus.append("经济与生态视角均提示需调整防治策略，建议综合低毒低成本方案")
        if not consensus:
            consensus.append("各 Agent 暂无强冲突，建议按风险优先级执行")

        max_warning_facts = max(
            (
                sum(
                    fact.severity in {FactSeverity.WARNING, FactSeverity.CRITICAL}
                    for fact in output.facts
                )
                for output in outputs
            ),
            default=0,
        )
        confident_warning = any(
            output.confidence >= 0.65
            and any(
                fact.severity in {FactSeverity.WARNING, FactSeverity.CRITICAL}
                for fact in output.facts
            )
            for output in outputs
        )
        if conflicts or max_warning_facts >= 2:
            risk_level = "high"
        elif confident_warning:
            risk_level = "medium"
        else:
            risk_level = "low"

        subject = getattr(context, "greenhouse_id", None) if context else None
        result_facts = [
            self._debate_fact(
                index=index,
                code=FactCode.DEBATE_CONFLICT_DETECTED,
                status=FactStatus.CONFLICT,
                severity=FactSeverity.WARNING,
                subject=subject,
                value=conflict_type,
                evidence_refs=refs,
                message=conflicts[index - 1],
            )
            for index, (conflict_type, refs) in enumerate(conflict_specs, start=1)
        ]
        result_facts.extend(
            self._debate_fact(
                index=index,
                code=FactCode.DEBATE_EVIDENCE_GAP,
                status=FactStatus.INSUFFICIENT,
                severity=FactSeverity.WARNING,
                subject=subject,
                value=gap_type,
                evidence_refs=refs,
                message=missing_evidence[index - 1],
            )
            for index, (gap_type, refs) in enumerate(gap_specs, start=1)
        )
        return DebateResult(
            consensus=consensus,
            conflicts=conflicts,
            missing_evidence=missing_evidence,
            risk_level=risk_level,
            facts=result_facts,
        )

    @staticmethod
    def _add_conflict(
        conflicts: list[str],
        specs: list[tuple[str, tuple[str, ...]]],
        message: str,
        conflict_type: str,
        *facts: StructuredFact | None,
    ) -> None:
        conflicts.append(message)
        specs.append(
            (
                conflict_type,
                tuple(fact.fact_id for fact in facts if fact is not None),
            )
        )

    @staticmethod
    def _debate_fact(
        *,
        index: int,
        code: FactCode,
        status: FactStatus,
        severity: FactSeverity,
        subject: str | None,
        value: str,
        evidence_refs: tuple[str, ...],
        message: str,
    ) -> StructuredFact:
        return StructuredFact(
            fact_id=f"debate:{subject or 'global'}:{code.value}:{index}",
            code=code,
            source="debate_engine",
            subject=subject,
            status=status,
            severity=severity,
            value=value,
            evidence_refs=evidence_refs,
            display_meta={"message": message},
        )


__all__ = ["DebateEngine"]
