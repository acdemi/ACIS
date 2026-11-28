"""SensorAgent — 传感器感知层"""
from __future__ import annotations

from acis.core.types import AgentOutput, RequestContext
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
        return AgentOutput(layer="感知层", agent=self.name, claim=claim, confidence=0.75 if is_anomalous else 0.65, evidence=evidence, warnings=warnings, recommendations=["对异常传感器复测，并查看最近 24 小时趋势"])