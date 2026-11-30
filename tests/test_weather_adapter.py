"""Tests for integrations/weather.py using httpx.MockTransport (fully offline,
no real network access)."""
from __future__ import annotations

import httpx

from integrations.weather import OpenMeteoAdapter, irradiance_to_solar_potential


def _mock_transport(handler):
    return httpx.MockTransport(handler)


def test_fetch_returns_live_observation_on_success():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"current": {"temperature_2m": 21.5, "cloud_cover": 40}})

    adapter = OpenMeteoAdapter(transport=_mock_transport(handler))
    observation = adapter.fetch(latitude=51.5, longitude=-0.1)
    assert observation.source == "open-meteo"
    assert observation.temperature_c == 21.5
    assert observation.cloud_cover_pct == 40
    assert observation.is_stale is False


def test_fetch_uses_cache_on_second_call_without_hitting_transport():
    call_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        return httpx.Response(200, json={"current": {"temperature_2m": 10.0, "cloud_cover": 5}})

    adapter = OpenMeteoAdapter(transport=_mock_transport(handler), cache_ttl_seconds=600)
    first = adapter.fetch(latitude=1.0, longitude=2.0)
    second = adapter.fetch(latitude=1.0, longitude=2.0)
    assert call_count == 1
    assert first == second


def test_fetch_falls_back_to_stale_cache_on_transport_failure():
    responses = iter(
        [
            httpx.Response(200, json={"current": {"temperature_2m": 18.0, "cloud_cover": 20}}),
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        try:
            return next(responses)
        except StopIteration:
            raise httpx.ConnectError("simulated network failure", request=request)

    adapter = OpenMeteoAdapter(transport=_mock_transport(handler), cache_ttl_seconds=0)
    first = adapter.fetch(latitude=5.0, longitude=6.0)
    assert first.is_stale is False

    second = adapter.fetch(latitude=5.0, longitude=6.0)
    assert second.is_stale is True
    assert second.temperature_c == first.temperature_c


def test_fetch_falls_back_to_fixture_when_nothing_cached_and_transport_fails():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("simulated network failure", request=request)

    adapter = OpenMeteoAdapter(transport=_mock_transport(handler), max_retries=1)
    observation = adapter.fetch(latitude=9.0, longitude=9.0)
    assert observation.source == "fixture-fallback"
    assert observation.is_stale is True


def test_fetch_retries_before_succeeding():
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] < 2:
            raise httpx.ConnectError("simulated transient failure", request=request)
        return httpx.Response(200, json={"current": {"temperature_2m": 12.0, "cloud_cover": 60}})

    adapter = OpenMeteoAdapter(transport=_mock_transport(handler), max_retries=3)
    observation = adapter.fetch(latitude=3.0, longitude=4.0)
    assert observation.source == "open-meteo"
    assert attempts["count"] == 2


def test_fetch_rejects_malformed_response_schema():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"unexpected": "shape"})

    adapter = OpenMeteoAdapter(transport=_mock_transport(handler), max_retries=1)
    observation = adapter.fetch(latitude=7.0, longitude=8.0)
    assert observation.source == "fixture-fallback"


def test_irradiance_to_solar_potential_temperature_derating():
    # At 25 C STC, 1000 W/m^2 -> 1.0 kWh/kWp
    assert irradiance_to_solar_potential(1000.0, 25.0) == 1.0
    # At 35 C (+10 C above STC), loses 4% -> 0.96 kWh/kWp
    assert irradiance_to_solar_potential(1000.0, 35.0) == 0.96
    # Negative irradiance clamped to 0
    assert irradiance_to_solar_potential(-20.0, 20.0) == 0.0


def test_fetch_hourly_solar_live_and_cached():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(
            200,
            json={
                "hourly": {
                    "time": [f"2024-06-01T{h:02d}:00" for h in range(24)],
                    "shortwave_radiation": [0.0] * 6 + [500.0] * 12 + [0.0] * 6,
                    "temperature_2m": [25.0] * 24,
                    "cloud_cover": [20.0] * 24,
                }
            },
        )

    adapter = OpenMeteoAdapter(transport=_mock_transport(handler))
    fc1 = adapter.fetch_hourly_solar(latitude=37.77, longitude=-122.42, hours=24)
    fc2 = adapter.fetch_hourly_solar(latitude=37.77, longitude=-122.42, hours=24)
    assert calls["n"] == 1
    assert fc1.source == "open-meteo"
    assert fc1.is_stale is False
    assert len(fc1.points) == 24
    assert fc1.points[12].solar_potential_kwh_per_kwp == 0.5
    assert fc2 == fc1


def test_fetch_hourly_solar_falls_back_when_offline():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline", request=request)

    adapter = OpenMeteoAdapter(transport=_mock_transport(handler), max_retries=1)
    fc = adapter.fetch_hourly_solar(latitude=23.81, longitude=90.41, hours=24)
    assert fc.source == "fixture-fallback"
    assert fc.is_stale is True
    assert len(fc.points) == 24
    assert max(p.shortwave_radiation_wm2 for p in fc.points) > 0.0