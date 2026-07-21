"""
Weather integration via Open-Meteo (free, no API key required).

Provides the dynamic rainfall features the flood model needs:
  * rain_forecast_24h_mm : total precipitation forecast for the next 24h
  * rain_last_72h_mm     : precipitation over the previous 72h (antecedent wetness)
  * rain_intensity_mmph  : peak hourly precipitation in the forecast window

If the API is unreachable, `get_rainfall_features` returns a `source="unavailable"`
payload with zeros so callers can degrade gracefully (static risk still computed).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Dict

import httpx

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"


def _sum(values) -> float:
    return float(sum(v for v in values if v is not None))


async def get_rainfall_features(lat: float, lon: float) -> Dict:
    """Fetch rainfall features for a coordinate. Async (used inside FastAPI)."""
    params = {
        "latitude": lat,
        "longitude": lon,
        "hourly": "precipitation",
        "past_days": 3,
        "forecast_days": 2,
        "timezone": "Africa/Lagos",
    }
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.get(FORECAST_URL, params=params)
            r.raise_for_status()
            data = r.json()
        return _parse(data)
    except Exception as exc:  # noqa: BLE001 - degrade gracefully
        return {
            "rain_forecast_24h_mm": 0.0,
            "rain_last_72h_mm": 0.0,
            "rain_intensity_mmph": 0.0,
            "source": "unavailable",
            "error": str(exc),
        }


def _parse(data: Dict) -> Dict:
    hourly = data.get("hourly", {})
    times = hourly.get("time", [])
    precip = hourly.get("precipitation", [])
    if not times or not precip:
        return {
            "rain_forecast_24h_mm": 0.0,
            "rain_last_72h_mm": 0.0,
            "rain_intensity_mmph": 0.0,
            "source": "open-meteo",
            "note": "no precipitation data returned",
        }

    # Parse timestamps (local Africa/Lagos, naive) and split around "now".
    parsed = []
    for t, p in zip(times, precip):
        try:
            dt = datetime.fromisoformat(t)
        except ValueError:
            continue
        parsed.append((dt, p if p is not None else 0.0))

    # "now" in Lagos time (UTC+1, no DST).
    now = datetime.now(timezone.utc).astimezone(timezone(timedelta(hours=1))).replace(tzinfo=None)

    past_72h = [p for dt, p in parsed if now - timedelta(hours=72) <= dt <= now]
    next_24h = [p for dt, p in parsed if now < dt <= now + timedelta(hours=24)]

    return {
        "rain_forecast_24h_mm": round(_sum(next_24h), 2),
        "rain_last_72h_mm": round(_sum(past_72h), 2),
        "rain_intensity_mmph": round(max(next_24h) if next_24h else 0.0, 2),
        "source": "open-meteo",
    }
