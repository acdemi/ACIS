"""SensorAgent — 传感器感知层"""
from __future__ import annotations

from acis.core.types import (
    AgentOutput,
    FactCode,
    FactSeverity,
    FactStatus,
    RequestContext,
    StructuredFact,
)
from acis.perception.sensors.provider import (
    PROVIDER_MOCK,
    SensorProvider,
    get_sensor_provider,
)
from acis.reasoning.rule_engine.sensor_anomaly import check_anomaly


class SensorAgent:
    name = "传感器Agent"

    def __init__(self, provider: SensorProvider | None = None) -> None:
        self.provider: SensorProvider = provider if provider is not None else get_sensor_provider()

    def run(self, context: RequestContext) -> AgentOutput:
        reading = self.provider.read(context.greenhouse_id)
        anomaly = check_anomaly(context.greenhouse_id)
        detection = anomaly.get("detection_result", {})
        is_anomalous = bool(detection.get("is_anomalous", False))
        score = float(detection.get("combined_score", 0.0))
        severity = detection.get("severity", "normal")
        claim = "传感器检测到异常" if is_anomalous else "传感器读数整体正常"
        warnings = []
        if is_anomalous:
            warnings.append(f"异常等级：{severity}，综合分数：{score}")
        if reading.is_fallback:
            warnings.append(
                f"传感器数据源 {reading.provider} 回退（{reading.fallback_reason_code}）"
            )
        evidence = {"reading": reading.payload, "anomaly": anomaly}
        if reading.provider != PROVIDER_MOCK:
            evidence["sensor_provider"] = reading.to_meta()
        facts: list[StructuredFact] = []
        if is_anomalous:
            facts.append(
                StructuredFact(
                    fact_id=f"sensor:{context.greenhouse_id}:{FactCode.SENSOR_ANOMALY.value}",
                    code=FactCode.SENSOR_ANOMALY,
                    source="sensor_agent",
                    subject=context.greenhouse_id,
                    status=FactStatus.ABNORMAL,
                    severity=(
                        FactSeverity.CRITICAL
                        if severity == "critical"
                        else FactSeverity.WARNING
                    ),
                    value=score,
                    confidence=0.75,
                )
            )
        readings = (
            reading.payload.get("readings", {})
            if isinstance(reading.payload, dict)
            else {}
        )
        facts.extend(self._environment_facts(context.greenhouse_id, readings))
        return AgentOutput(
            layer="感知层",
            agent=self.name,
            claim=claim,
            confidence=0.75 if is_anomalous else 0.65,
            evidence=evidence,
            warnings=warnings,
            recommendations=["对异常传感器复测，并查看最近 24 小时趋势"],
            facts=facts,
        )

    @staticmethod
    def _environment_facts(
        greenhouse_id: str, readings: dict[str, object]
    ) -> list[StructuredFact]:
        """Emit threshold facts exactly where the numeric decision is made."""

        checks = (
            (
                "air_humidity",
                FactCode.ENV_HUMIDITY_HIGH,
                "relative_humidity",
                "%",
                80.0,
                "above",
            ),
            (
                "air_humidity",
                FactCode.ENV_HUMIDITY_LOW,
                "relative_humidity",
                "%",
                55.0,
                "below",
            ),
            (
                "air_temperature",
                FactCode.ENV_TEMP_HIGH,
                "air_temperature",
                "°C",
                30.0,
                "above",
            ),
            (
                "air_temperature",
                FactCode.ENV_TEMP_LOW,
                "air_temperature",
                "°C",
                8.0,
                "below",
            ),
            (
                "soil_moisture",
                FactCode.SOIL_MOISTURE_LOW,
                "soil_moisture",
                "%",
                35.0,
                "below",
            ),
            (
                "soil_moisture",
                FactCode.SOIL_MOISTURE_HIGH,
                "soil_moisture",
                "%",
                70.0,
                "above",
            ),
        )
        facts: list[StructuredFact] = []
        for reading_key, code, metric, unit, threshold, direction in checks:
            raw = readings.get(reading_key)
            if raw is None or isinstance(raw, bool):
                continue
            try:
                value = float(raw)
            except (TypeError, ValueError):
                continue
            triggered = value > threshold if direction == "above" else value < threshold
            if not triggered:
                continue
            facts.append(
                StructuredFact(
                    fact_id=f"sensor:{greenhouse_id}:{code.value}",
                    code=code,
                    source="sensor_agent",
                    subject=greenhouse_id,
                    status=FactStatus.ABNORMAL,
                    severity=FactSeverity.WARNING,
                    metric=metric,
                    value=value,
                    unit=unit,
                    threshold_result=direction,
                    confidence=0.75,
                )
            )
        return facts
