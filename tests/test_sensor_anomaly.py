"""Deterministic coverage for the three-layer sensor anomaly detector."""

from __future__ import annotations

import random

import pytest

import acis.reasoning.rule_engine.sensor_anomaly as sensor_anomaly

FIXED_NOW = "2026-06-01T12:00:00"


@pytest.fixture(autouse=True)
def pinned_environment(monkeypatch):
    monkeypatch.setenv("ACIS_FIXED_NOW", FIXED_NOW)
    monkeypatch.delenv("ACIS_MODEL_SEED", raising=False)
    sensor_anomaly.clear_model_caches()
    yield
    sensor_anomaly.clear_model_caches()


def _history(points: int = 24, temperature: float = 25.0):
    return [
        {
            "timestamp": FIXED_NOW,
            "readings": {
                "air_temperature": temperature,
                "air_humidity": 60.0,
                "soil_moisture": 45.0,
                "soil_temperature": 22.0,
                "co2_concentration": 800.0,
                "light_intensity": 20000.0,
                "soil_ph": 6.5,
            },
        }
        for _ in range(points)
    ]


def test_fixed_now_pins_sensor_timestamp():
    reading = sensor_anomaly.get_current_reading("gh-a")

    assert reading["timestamp"] == FIXED_NOW


def test_tod_is_time_of_day_dependent():
    assert sensor_anomaly._tod(12)["temp"] > 0
    assert sensor_anomaly._tod(2)["temp"] == -2.0


def test_layer1_flags_out_of_range_sensor(monkeypatch):
    monkeypatch.setattr(sensor_anomaly, "_fit_isolation_forest", lambda gh_id: None)
    rd = {"air_temperature": 40.0, "air_humidity": 60.0, "soil_moisture": 45.0}

    result = sensor_anomaly.Layer1().detect(rd, "gh-a")

    assert any(a["sensor"] == "air_temperature" for a in result["anomalies"])


def test_layer1_accepts_in_range_readings(monkeypatch):
    monkeypatch.setattr(sensor_anomaly, "_fit_isolation_forest", lambda gh_id: None)
    rd = {
        "air_temperature": 25.0,
        "air_humidity": 60.0,
        "soil_moisture": 45.0,
        "soil_temperature": 22.0,
        "co2_concentration": 800.0,
        "light_intensity": 20000.0,
        "soil_ph": 6.5,
    }

    result = sensor_anomaly.Layer1().detect(rd, "gh-a")

    assert result["anomalies"] == []


def test_layer2_rule_fallback_flags_hot_humid(monkeypatch):
    monkeypatch.setattr(sensor_anomaly, "_train_lstm_ae", lambda gh_id: None)
    rd = {
        "air_temperature": 30.0,
        "air_humidity": 85.0,
        "soil_moisture": 45.0,
        "soil_temperature": 22.0,
    }

    result = sensor_anomaly.Layer2().detect(rd, _history(), "gh-a")

    assert result["engine"] == "rule_based_fallback"
    rules = {violation.get("rule") for violation in result["violations"]}
    assert {"temp_humid_coupling", "high_humidity"} <= rules


def test_layer3_linear_fallback_detects_deviation(monkeypatch):
    monkeypatch.setattr(sensor_anomaly, "_get_chronos", lambda: None)
    rd = {"air_temperature": 35.0, "air_humidity": 60.0, "soil_moisture": 45.0}

    result = sensor_anomaly.Layer3().detect(rd, _history(12))

    assert result["engine"] == "linear_regression_fallback"
    assert result["predictions"]
    assert result["score"] > 0


def test_check_anomaly_is_reproducible_with_fixed_clock_and_seed(monkeypatch):
    monkeypatch.setattr(sensor_anomaly, "_fit_isolation_forest", lambda gh_id: None)
    monkeypatch.setattr(sensor_anomaly, "_train_lstm_ae", lambda gh_id: None)
    monkeypatch.setattr(sensor_anomaly, "_get_chronos", lambda: None)

    random.seed(7)
    first = sensor_anomaly.check_anomaly("gh-a")
    random.seed(7)
    second = sensor_anomaly.check_anomaly("gh-a")

    assert first["timestamp"] == second["timestamp"] == FIXED_NOW
    assert first["current_readings"] == second["current_readings"]
    assert first["detection_result"] == second["detection_result"]


def test_clear_model_caches_resets_trained_state():
    sensor_anomaly._IF_TRIED.add(("gh-a", 42))
    sensor_anomaly._LSTM_TRIED.add(("gh-a", 42))

    sensor_anomaly.clear_model_caches()

    assert sensor_anomaly._IF_TRIED == set()
    assert sensor_anomaly._LSTM_TRIED == set()


def test_model_seed_reads_environment(monkeypatch):
    monkeypatch.setenv("ACIS_MODEL_SEED", "99")
    assert sensor_anomaly._model_seed() == 99

    monkeypatch.setenv("ACIS_MODEL_SEED", "not-an-integer")
    assert sensor_anomaly._model_seed() == 42
