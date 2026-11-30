"""Live weather and hourly solar irradiance integration via Open-Meteo.

Preserves the offline-resilient adapter pattern:
  - Bounded retries with exponential backoff
  - In-memory TTL cache keyed by rounded (lat, lon)
  - Graceful fallback to stale cache, then synthetic deterministic fixtures
  - Injectable ``httpx.BaseTransport`` for 100% offline unit tests
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

import httpx
from pydantic import BaseModel, ValidationError

from domain.models import HourlySolarForecast, HourlySolarPoint

OPEN_METEO_BASE_URL = "https://api.open-meteo.com/v1/forecast"
DEFAULT_TIMEOUT_SECONDS = 5.0
DEFAULT_MAX_RETRIES = 2
DEFAULT_CACHE_TTL_SECONDS = 600.0

# Used only if the API has never been reachable and nothing is cached yet.
FIXTURE_FALLBACK_TEMPERATURE_C = 15.0
FIXTURE_FALLBACK_CLOUD_COVER_PCT = 50.0


class _OpenMeteoResponseSchema(BaseModel):
    """Validates just the current-weather fields GridLens consumes."""

    current: dict


class _OpenMeteoHourlySchema(BaseModel):
    """Validates hourly irradiance, temperature, and cloud-cover arrays."""

    hourly: dict[str, list]


@dataclass(frozen=True)
class WeatherObservation:
    source: str
    fetched_at: datetime
    temperature_c: float
    cloud_cover_pct: float
    is_stale: bool


class WeatherAdapterError(RuntimeError):
    """Raised only when neither live, cached, nor fallback data is available."""


def irradiance_to_solar_potential(
    shortwave_radiation_wm2: float,
    temperature_c: float = 25.0,
) -> float:
    """Convert hourly Global Horizontal Irradiance (W/m^2) to kWh per kWp.

    Uses Standard Test Conditions (1000 W/m^2 at 25 C) with a crystalline-silicon
    temperature derating coefficient of -0.4%/C above 25 C.
    """
    ghi = max(0.0, float(shortwave_radiation_wm2))
    temp_factor = max(0.75, 1.0 - 0.004 * max(0.0, float(temperature_c) - 25.0))
    return round((ghi / 1000.0) * temp_factor, 6)


def _synthetic_hourly_solar_fallback(
    latitude: float,
    longitude: float,
    hours: int,
) -> HourlySolarForecast:
    """Deterministic bell-curve fallback when Open-Meteo is unreachable."""
    base_ts = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    points: list[HourlySolarPoint] = []
    for h in range(hours):
        ts = base_ts + timedelta(hours=h)
        hour_of_day = ts.hour
        if 6 <= hour_of_day <= 18:
            # Smooth half-sine irradiance peaking at 750 W/m^2 at solar noon
            rad = 750.0 * math.sin(math.pi * (hour_of_day - 6) / 12.0)
        else:
            rad = 0.0
        temp = FIXTURE_FALLBACK_TEMPERATURE_C + 5.0 * (rad / 750.0)
        points.append(
            HourlySolarPoint(
                timestamp=ts,
                shortwave_radiation_wm2=round(rad, 2),
                temperature_c=round(temp, 2),
                cloud_cover_pct=FIXTURE_FALLBACK_CLOUD_COVER_PCT,
                solar_potential_kwh_per_kwp=irradiance_to_solar_potential(rad, temp),
            )
        )
    return HourlySolarForecast(
        source="fixture-fallback",
        latitude=latitude,
        longitude=longitude,
        fetched_at=datetime.now(UTC),
        is_stale=True,
        points=points,
    )


class OpenMeteoAdapter:
    def __init__(
        self,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        max_retries: int = DEFAULT_MAX_RETRIES,
        cache_ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._timeout_seconds = timeout_seconds
        self._max_retries = max_retries
        self._cache_ttl_seconds = cache_ttl_seconds
        self._transport = transport
        self._cache: dict[tuple[float, float], tuple[WeatherObservation, float]] = {}
        self._hourly_cache: dict[tuple[float, float, int], tuple[HourlySolarForecast, float]] = {}

    def fetch(self, latitude: float, longitude: float) -> WeatherObservation:
        cache_key = (round(latitude, 3), round(longitude, 3))
        cached_entry = self._cache.get(cache_key)

        if cached_entry is not None and not self._is_expired(cached_entry[1]):
            return cached_entry[0]

        try:
            observation = self._fetch_live(latitude, longitude)
            self._cache[cache_key] = (observation, time.time())
            return observation
        except (httpx.HTTPError, ValidationError, KeyError):
            if cached_entry is not None:
                return replace(cached_entry[0], is_stale=True)
            return WeatherObservation(
                source="fixture-fallback",
                fetched_at=datetime.now(UTC),
                temperature_c=FIXTURE_FALLBACK_TEMPERATURE_C,
                cloud_cover_pct=FIXTURE_FALLBACK_CLOUD_COVER_PCT,
                is_stale=True,
            )

    def fetch_hourly_solar(
        self,
        latitude: float,
        longitude: float,
        hours: int = 24,
    ) -> HourlySolarForecast:
        """Fetch live hourly shortwave radiation, temperature, and cloud cover.

        Returns an ``HourlySolarForecast`` with ``solar_potential_kwh_per_kwp``
        ready to plug directly into ``FixtureRow``. Falls back to stale cache
        or deterministic synthetic bell-curve data when offline.
        """
        if hours < 1 or hours > 168:
            raise ValueError(f"hours must be between 1 and 168, got {hours}")

        cache_key = (round(latitude, 3), round(longitude, 3), hours)
        cached_entry = self._hourly_cache.get(cache_key)

        if cached_entry is not None and not self._is_expired(cached_entry[1]):
            return cached_entry[0]

        try:
            forecast = self._fetch_hourly_live(latitude, longitude, hours)
            self._hourly_cache[cache_key] = (forecast, time.time())
            return forecast
        except (httpx.HTTPError, ValidationError, KeyError, ValueError):
            if cached_entry is not None:
                stale = cached_entry[0].model_copy(update={"is_stale": True})
                return stale
            return _synthetic_hourly_solar_fallback(latitude, longitude, hours)

    def _fetch_live(self, latitude: float, longitude: float) -> WeatherObservation:
        last_error: Exception | None = None
        with httpx.Client(transport=self._transport, timeout=self._timeout_seconds) as client:
            for attempt in range(1, self._max_retries + 1):
                try:
                    response = client.get(
                        OPEN_METEO_BASE_URL,
                        params={
                            "latitude": latitude,
                            "longitude": longitude,
                            "current": "temperature_2m,cloud_cover",
                        },
                    )
                    response.raise_for_status()
                    validated = _OpenMeteoResponseSchema.model_validate(response.json())
                    current = validated.current
                    return WeatherObservation(
                        source="open-meteo",
                        fetched_at=datetime.now(UTC),
                        temperature_c=float(current["temperature_2m"]),
                        cloud_cover_pct=float(current["cloud_cover"]),
                        is_stale=False,
                    )
                except (httpx.HTTPError, ValidationError, KeyError) as exc:
                    last_error = exc
                    if attempt < self._max_retries:
                        time.sleep(min(2**attempt * 0.05, 1.0))
        raise last_error  # type: ignore[misc]

    def _fetch_hourly_live(
        self,
        latitude: float,
        longitude: float,
        hours: int,
    ) -> HourlySolarForecast:
        forecast_days = max(1, min(7, math.ceil(hours / 24)))
        last_error: Exception | None = None
        with httpx.Client(transport=self._transport, timeout=self._timeout_seconds) as client:
            for attempt in range(1, self._max_retries + 1):
                try:
                    response = client.get(
                        OPEN_METEO_BASE_URL,
                        params={
                            "latitude": latitude,
                            "longitude": longitude,
                            "hourly": "shortwave_radiation,temperature_2m,cloud_cover",
                            "forecast_days": forecast_days,
                            "timezone": "UTC",
                        },
                    )
                    response.raise_for_status()
                    validated = _OpenMeteoHourlySchema.model_validate(response.json())
                    hourly = validated.hourly
                    times = hourly["time"][:hours]
                    rads = hourly["shortwave_radiation"][:hours]
                    temps = hourly["temperature_2m"][:hours]
                    clouds = hourly["cloud_cover"][:hours]
                    if len(times) < hours:
                        raise ValueError(f"Expected {hours} hourly entries, got {len(times)}")

                    points: list[HourlySolarPoint] = []
                    for t_str, rad, temp, cloud in zip(times, rads, temps, clouds):
                        rad_val = max(0.0, float(rad or 0.0))
                        temp_val = float(temp if temp is not None else 25.0)
                        cloud_val = min(100.0, max(0.0, float(cloud or 0.0)))
                        points.append(
                            HourlySolarPoint(
                                timestamp=datetime.fromisoformat(t_str),
                                shortwave_radiation_wm2=round(rad_val, 2),
                                temperature_c=round(temp_val, 2),
                                cloud_cover_pct=round(cloud_val, 1),
                                solar_potential_kwh_per_kwp=irradiance_to_solar_potential(
                                    rad_val, temp_val
                                ),
                            )
                        )
                    return HourlySolarForecast(
                        source="open-meteo",
                        latitude=latitude,
                        longitude=longitude,
                        fetched_at=datetime.now(UTC),
                        is_stale=False,
                        points=points,
                    )
                except (httpx.HTTPError, ValidationError, KeyError, ValueError) as exc:
                    last_error = exc
                    if attempt < self._max_retries:
                        time.sleep(min(2**attempt * 0.05, 1.0))
        raise last_error  # type: ignore[misc]

    def _is_expired(self, cached_at: float) -> bool:
        return (time.time() - cached_at) > self._cache_ttl_seconds