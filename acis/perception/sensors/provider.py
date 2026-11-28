"""Sensor reading providers.

Default behaviour is unchanged: :class:`MockSensorProvider` wraps the historical
simulator in :mod:`acis.reasoning.rule_engine.sensor_anomaly`, so its payload is
byte-for-byte the simulator output. :class:`HttpSensorProvider` reads a real
endpoint and never raises: timeouts, transport errors, non-200 responses and
malformed payloads fall back to the simulator with a ``fallback_reason_code``.
"""

from __future__ import annotations

import logging
import math
import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

from acis.reasoning.rule_engine.sensor_anomaly import get_current_reading

logger = logging.getLogger(__name__)

PROVIDER_MOCK = "mock"
PROVIDER_HTTP = "http"
DEFAULT_TIMEOUT_S = 2.0

REASON_HTTP_TIMEOUT = "sensor_http_timeout"
REASON_HTTP_ERROR = "sensor_http_error"
REASON_INVALID_PAYLOAD = "sensor_invalid_payload"
REASON_CONFIG_INVALID = "sensor_config_invalid"

SENSOR_FIELDS = (
    "air_temperature",
    "air_humidity",
    "soil_moisture",
    "soil_temperature",
    "co2_concentration",
    "light_intensity",
    "soil_ph",
)


@dataclass(frozen=True)
class SensorReading:
    """One reading plus provenance; ``payload`` keeps the legacy dict shape."""

    payload: dict[str, Any]
    provider: str
    fallback_reason_code: str | None = None

    @property
    def is_fallback(self) -> bool:
        return self.fallback_reason_code is not None

    def to_meta(self) -> dict[str, Any]:
        return {"provider": self.provider, "fallback_reason_code": self.fallback_reason_code}


@runtime_checkable
class SensorProvider(Protocol):
    """Source of greenhouse sensor readings."""

    name: str

    def read(self, greenhouse_id: str) -> SensorReading:
        ...


class _InvalidPayload(Exception):
    """Internal signal: the remote payload cannot be normalised."""


class MockSensorProvider:
    """Default provider: the deterministic-per-call simulator."""

    name = PROVIDER_MOCK

    def __init__(self, *, config_note: str | None = None) -> None:
        self.config_note = config_note

    def read(self, greenhouse_id: str) -> SensorReading:
        return SensorReading(payload=get_current_reading(greenhouse_id), provider=self.name)


class HttpSensorProvider:
    """Reads a JSON endpoint; any failure falls back to another provider."""

    name = PROVIDER_HTTP

    def __init__(
        self,
        endpoint: str,
        *,
        timeout: float = DEFAULT_TIMEOUT_S,
        fallback: SensorProvider | None = None,
        client: Any | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        endpoint = str(endpoint).strip()
        if not endpoint:
            raise ValueError("endpoint must be a non-empty URL")
        self.endpoint = endpoint
        self.timeout = float(timeout)
        self.headers = dict(headers or {})
        self._injected_client = client
        self._client_instance: Any | None = client
        self._fallback_provider: SensorProvider = fallback or MockSensorProvider()

    def _client(self) -> Any:
        if self._client_instance is None:
            import httpx

            self._client_instance = httpx.Client(timeout=self.timeout)
        return self._client_instance

    def read(self, greenhouse_id: str) -> SensorReading:
        try:
            response = self._client().get(
                self.endpoint,
                params={"greenhouse_id": greenhouse_id},
                timeout=self.timeout,
                headers=self.headers or None,
            )
            if int(getattr(response, "status_code", 0)) != 200:
                return self._fallback(greenhouse_id, REASON_HTTP_ERROR)
            payload = self._parse(response, greenhouse_id)
        except _InvalidPayload:
            return self._fallback(greenhouse_id, REASON_INVALID_PAYLOAD)
        except Exception as exc:  # noqa: BLE001 - a provider must never break the pipeline
            reason = REASON_HTTP_TIMEOUT if _is_timeout(exc) else REASON_HTTP_ERROR
            logger.warning("sensor http provider failed (%s): %s", reason, exc)
            return self._fallback(greenhouse_id, reason)
        return SensorReading(payload=payload, provider=self.name)

    def _parse(self, response: Any, greenhouse_id: str) -> dict[str, Any]:
        try:
            data = response.json()
        except ValueError as exc:
            raise _InvalidPayload(f"invalid json: {exc}") from exc
        return _normalise_payload(data, greenhouse_id)

    def _fallback(self, greenhouse_id: str, reason: str) -> SensorReading:
        logger.warning("sensor http provider fallback: %s (%s)", reason, self.endpoint)
        reading = self._fallback_provider.read(greenhouse_id)
        return SensorReading(
            payload=reading.payload, provider=self.name, fallback_reason_code=reason
        )


def _normalise_payload(data: Any, greenhouse_id: str) -> dict[str, Any]:
    if not isinstance(data, Mapping):
        raise _InvalidPayload("payload is not an object")
    readings = data.get("readings")
    if not isinstance(readings, Mapping):
        raise _InvalidPayload("payload has no readings object")
    clean: dict[str, Any] = {}
    for field, value in readings.items():
        if field in SENSOR_FIELDS:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise _InvalidPayload(f"non-numeric reading for {field}")
            if not math.isfinite(float(value)):
                raise _InvalidPayload(f"non-finite reading for {field}")
        clean[str(field)] = value
    if not any(field in clean for field in SENSOR_FIELDS):
        raise _InvalidPayload("payload has no known sensor field")
    timestamp = data.get("timestamp")
    injected = data.get("anomaly_injected")
    reported_id = data.get("greenhouse_id")
    return {
        "timestamp": timestamp if isinstance(timestamp, str) and timestamp else datetime.now().isoformat(),
        "greenhouse_id": reported_id if isinstance(reported_id, str) and reported_id else greenhouse_id,
        "readings": clean,
        "anomaly_injected": dict(injected) if isinstance(injected, Mapping) else {},
    }


def _is_timeout(exc: Exception) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    try:
        import httpx
    except ImportError:
        return False
    return isinstance(exc, httpx.TimeoutException)


def _parse_timeout(raw: str | None) -> float:
    if raw is None or not str(raw).strip():
        return DEFAULT_TIMEOUT_S
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT_S
    return value if math.isfinite(value) and value > 0 else DEFAULT_TIMEOUT_S


def get_sensor_provider(env: Mapping[str, str] | None = None) -> SensorProvider:
    """Build the configured provider; unknown/partial config degrades to mock."""
    source = os.environ if env is None else env
    name = (source.get("ACIS_SENSOR_PROVIDER") or PROVIDER_MOCK).strip().lower()
    if name in ("", PROVIDER_MOCK):
        return MockSensorProvider()
    if name != PROVIDER_HTTP:
        logger.warning(
            "unknown ACIS_SENSOR_PROVIDER=%r, falling back to %s", name, PROVIDER_MOCK
        )
        return MockSensorProvider(config_note=REASON_CONFIG_INVALID)
    endpoint = (source.get("ACIS_SENSOR_HTTP_URL") or "").strip()
    if not endpoint:
        logger.warning(
            "ACIS_SENSOR_PROVIDER=%s without ACIS_SENSOR_HTTP_URL, falling back to %s",
            PROVIDER_HTTP,
            PROVIDER_MOCK,
        )
        return MockSensorProvider(config_note=REASON_CONFIG_INVALID)
    timeout = _parse_timeout(source.get("ACIS_SENSOR_HTTP_TIMEOUT"))
    return HttpSensorProvider(endpoint, timeout=timeout)
