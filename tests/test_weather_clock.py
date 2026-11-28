"""Reproducible-clock behaviour for the simulated weather service."""

from __future__ import annotations

import random
from datetime import datetime

import acis.agents.weather as weather

FIXED_NOW = "2026-06-01T12:00:00"


def test_fixed_now_pins_weather_time(monkeypatch):
    monkeypatch.setenv("ACIS_FIXED_NOW", FIXED_NOW)

    assert weather.get_current_weather()["time"] == FIXED_NOW


def test_explicit_now_overrides_environment(monkeypatch):
    monkeypatch.setenv("ACIS_FIXED_NOW", FIXED_NOW)
    explicit = datetime(2025, 1, 2, 3, 4, 5)

    assert weather.get_current_weather(now=explicit)["time"] == explicit.isoformat()


def test_weather_is_reproducible_with_seed_and_clock(monkeypatch):
    monkeypatch.setenv("ACIS_FIXED_NOW", FIXED_NOW)

    random.seed(7)
    first = weather.get_weather_for_irrigation()
    random.seed(7)
    second = weather.get_weather_for_irrigation()

    assert first == second
    assert (
        first["irrigation_advice"]["should_irrigate"]
        == second["irrigation_advice"]["should_irrigate"]
    )


def test_invalid_fixed_now_falls_back_to_wall_clock(monkeypatch):
    monkeypatch.setenv("ACIS_FIXED_NOW", "not-a-timestamp")

    value = weather.get_current_weather()

    assert isinstance(value["time"], str)
    assert "T" in value["time"]
