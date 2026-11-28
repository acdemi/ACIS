"""Unit tests for the M4-2 sensor provider layer."""
from __future__ import annotations

import httpx
import pytest

from acis.agents.sensor_agent import SensorAgent
from acis.core.types import RequestContext
from acis.perception.sensors import provider as provider_mod
from acis.perception.sensors.provider import (
    DEFAULT_TIMEOUT_S,
    PROVIDER_HTTP,
    PROVIDER_MOCK,
    REASON_CONFIG_INVALID,
    REASON_HTTP_ERROR,
    REASON_HTTP_TIMEOUT,
    REASON_INVALID_PAYLOAD,
    HttpSensorProvider,
    MockSensorProvider,
    SensorProvider,
    SensorReading,
    get_sensor_provider,
)
from acis.reasoning.rule_engine import sensor_anomaly


class _FakeResponse:
    def __init__(self, payload=None, *, status_code=200, json_error=None):
        self._payload = payload
        self.status_code = status_code
        self._json_error = json_error

    def json(self):
        if self._json_error is not None:
            raise self._json_error
        return self._payload


class _FakeClient:
    def __init__(self, *, response=None, exc=None):
        self._response = response
        self._exc = exc
        self.calls = []

    def get(self, url, params=None, timeout=None, headers=None):
        self.calls.append({"url": url, "params": params, "timeout": timeout, "headers": headers})
        if self._exc is not None:
            raise self._exc
        return self._response


class _StubProvider:
    name = "stub"

    def __init__(self, payload):
        self._payload = payload

    def read(self, greenhouse_id):
        return SensorReading(payload=self._payload, provider=self.name)


def _valid_payload():
    return {
        "timestamp": "2026-11-28T10:00:00",
        "greenhouse_id": "gh-a",
        "readings": {
            "air_temperature": 26.5,
            "air_humidity": 64.0,
            "soil_moisture": 44.0,
            "soil_temperature": 23.5,
            "co2_concentration": 810.0,
            "light_intensity": 24000.0,
            "soil_ph": 6.6,
        },
    }


def _assert_simulator_payload(payload, greenhouse_id="gh-a"):
    expected = sensor_anomaly.get_current_reading(greenhouse_id)
    assert payload["timestamp"]
    def strip(data):
        return {k: v for k, v in data.items() if k != "timestamp"}

    assert strip(payload) == strip(expected)


def _context(greenhouse_id="gh-a"):
    return RequestContext(query="传感器读数", greenhouse_id=greenhouse_id, crop="tomato")


@pytest.fixture()
def deterministic_readings(monkeypatch):
    monkeypatch.setattr(sensor_anomaly.random, "uniform", lambda a, b: 0.0)


# --- MockSensorProvider -------------------------------------------------


def test_mock_provider_matches_legacy_simulator(deterministic_readings):
    reading = MockSensorProvider().read("gh-a")
    _assert_simulator_payload(reading.payload)
    assert reading.provider == PROVIDER_MOCK
    assert reading.fallback_reason_code is None
    assert reading.is_fallback is False


def test_mock_provider_keeps_unknown_greenhouse_payload():
    assert MockSensorProvider().read("gh-z").payload == {"error": "unknown: gh-z"}


# --- HttpSensorProvider happy paths -------------------------------------


def test_http_provider_parses_valid_payload():
    client = _FakeClient(response=_FakeResponse(_valid_payload()))
    reading = HttpSensorProvider("http://sensors.local/read", client=client).read("gh-a")
    assert reading.provider == PROVIDER_HTTP
    assert reading.fallback_reason_code is None
    assert reading.payload["readings"]["air_temperature"] == 26.5
    assert reading.payload["timestamp"] == "2026-11-28T10:00:00"
    assert reading.payload["anomaly_injected"] == {}
    assert client.calls[0]["params"] == {"greenhouse_id": "gh-a"}


def test_http_provider_works_through_real_httpx_transport():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["greenhouse_id"] == "gh-a"
        return httpx.Response(200, json=_valid_payload())

    client = httpx.Client(transport=httpx.MockTransport(handler))
    reading = HttpSensorProvider("http://sensors.local/readings", client=client).read("gh-a")
    assert reading.fallback_reason_code is None
    assert reading.payload["greenhouse_id"] == "gh-a"


def test_http_provider_fills_missing_metadata():
    payload = {"readings": {"air_temperature": 25}}
    reading = HttpSensorProvider(
        "http://sensors.local/read", client=_FakeClient(response=_FakeResponse(payload))
    ).read("gh-b")
    assert reading.payload["greenhouse_id"] == "gh-b"
    assert reading.payload["timestamp"]
    assert reading.payload["readings"] == {"air_temperature": 25}


# --- HttpSensorProvider fallbacks ---------------------------------------


@pytest.mark.parametrize(
    ("response", "exc", "expected_reason", "expected_label"),
    [
        (None, httpx.ReadTimeout("slow"), REASON_HTTP_TIMEOUT, "sensor_http_timeout"),
        (None, httpx.ConnectError("down"), REASON_HTTP_ERROR, "sensor_http_error"),
        (_FakeResponse({"readings": {}}, status_code=500), None, REASON_HTTP_ERROR, "sensor_http_error"),
        (
            _FakeResponse(None, json_error=ValueError("bad json")),
            None,
            REASON_INVALID_PAYLOAD,
            "sensor_invalid_payload",
        ),
        (_FakeResponse(["not", "an", "object"]), None, REASON_INVALID_PAYLOAD, "sensor_invalid_payload"),
        (_FakeResponse({"readings": {"air_temperature": "26.5"}}), None, REASON_INVALID_PAYLOAD, "sensor_invalid_payload"),
        (_FakeResponse({"readings": {"soil_ph": float("nan")}}), None, REASON_INVALID_PAYLOAD, "sensor_invalid_payload"),
        (_FakeResponse({"readings": {"unknown_field": 1}}), None, REASON_INVALID_PAYLOAD, "sensor_invalid_payload"),
    ],
)
def test_http_provider_falls_back_with_reason(
    deterministic_readings, response, exc, expected_reason, expected_label
):
    reading = HttpSensorProvider(
        "http://sensors.local/read", client=_FakeClient(response=response, exc=exc)
    ).read("gh-a")
    assert reading.provider == PROVIDER_HTTP
    assert reading.fallback_reason_code == expected_reason == expected_label
    assert reading.is_fallback is True
    _assert_simulator_payload(reading.payload)


def test_http_provider_uses_custom_fallback_provider():
    stub = _StubProvider({"readings": {"air_temperature": 1.0}})
    reading = HttpSensorProvider(
        "http://sensors.local/read",
        client=_FakeClient(exc=httpx.ConnectError("down")),
        fallback=stub,
    ).read("gh-a")
    assert reading.payload == {"readings": {"air_temperature": 1.0}}
    assert reading.fallback_reason_code == REASON_HTTP_ERROR


def test_http_provider_rejects_empty_endpoint():
    with pytest.raises(ValueError):
        HttpSensorProvider("   ")


# --- factory ------------------------------------------------------------


def test_factory_defaults_to_mock():
    assert isinstance(get_sensor_provider({}), MockSensorProvider)
    assert isinstance(get_sensor_provider({"ACIS_SENSOR_PROVIDER": " MOCK "}), MockSensorProvider)


def test_factory_builds_http_provider_from_env():
    built = get_sensor_provider(
        {
            "ACIS_SENSOR_PROVIDER": PROVIDER_HTTP,
            "ACIS_SENSOR_HTTP_URL": "http://sensors.local/read",
            "ACIS_SENSOR_HTTP_TIMEOUT": "0.5",
        }
    )
    assert isinstance(built, HttpSensorProvider)
    assert built.endpoint == "http://sensors.local/read"
    assert built.timeout == 0.5


@pytest.mark.parametrize("raw", [None, "", "abc", "0", "-1"])
def test_factory_falls_back_to_default_timeout(raw):
    env = {"ACIS_SENSOR_PROVIDER": PROVIDER_HTTP, "ACIS_SENSOR_HTTP_URL": "http://x/read"}
    if raw is not None:
        env["ACIS_SENSOR_HTTP_TIMEOUT"] = raw
    assert get_sensor_provider(env).timeout == DEFAULT_TIMEOUT_S


@pytest.mark.parametrize(
    "env",
    [
        {"ACIS_SENSOR_PROVIDER": PROVIDER_HTTP},
        {"ACIS_SENSOR_PROVIDER": PROVIDER_HTTP, "ACIS_SENSOR_HTTP_URL": "  "},
        {"ACIS_SENSOR_PROVIDER": "modbus"},
    ],
)
def test_factory_degrades_invalid_config_to_mock(env):
    built = get_sensor_provider(env)
    assert isinstance(built, MockSensorProvider)
    assert built.config_note == REASON_CONFIG_INVALID


def test_factory_reads_process_environment(monkeypatch):
    monkeypatch.setenv("ACIS_SENSOR_PROVIDER", PROVIDER_HTTP)
    monkeypatch.setenv("ACIS_SENSOR_HTTP_URL", "http://sensors.local/read")
    assert isinstance(get_sensor_provider(), HttpSensorProvider)


def test_provider_protocol_accepts_both_implementations():
    assert isinstance(MockSensorProvider(), SensorProvider)
    assert isinstance(HttpSensorProvider("http://x/read"), SensorProvider)


# --- SensorAgent integration --------------------------------------------


def test_sensor_agent_default_evidence_matches_legacy_shape(deterministic_readings):
    output = SensorAgent().run(_context())
    assert set(output.evidence) == {"reading", "anomaly"}
    _assert_simulator_payload(output.evidence["reading"])
    assert output.confidence in (0.65, 0.75)


def test_sensor_agent_uses_injected_provider():
    canned = {"timestamp": "2026-11-28T09:00:00", "greenhouse_id": "gh-a",
              "readings": {"air_temperature": 31.0}, "anomaly_injected": {}}
    output = SensorAgent(provider=_StubProvider(canned)).run(_context())
    assert output.evidence["reading"] == canned
    assert "sensor_provider" in output.evidence
    assert output.evidence["sensor_provider"]["provider"] == "stub"


def test_sensor_agent_reports_provider_fallback(deterministic_readings):
    agent = SensorAgent(
        provider=HttpSensorProvider(
            "http://sensors.local/read", client=_FakeClient(exc=httpx.ReadTimeout("slow"))
        )
    )
    output = agent.run(_context())
    assert output.evidence["sensor_provider"] == {
        "provider": PROVIDER_HTTP,
        "fallback_reason_code": REASON_HTTP_TIMEOUT,
    }
    assert any(REASON_HTTP_TIMEOUT in item for item in output.warnings)
    assert output.claim in ("传感器检测到异常", "传感器读数整体正常")


def test_provider_module_exposes_reason_codes():
    assert provider_mod.REASON_HTTP_TIMEOUT == "sensor_http_timeout"
    assert provider_mod.REASON_HTTP_ERROR == "sensor_http_error"
    assert provider_mod.REASON_INVALID_PAYLOAD == "sensor_invalid_payload"
    assert provider_mod.REASON_CONFIG_INVALID == "sensor_config_invalid"