"""
Feature engineering shared by training and inference.

A prediction combines two groups of features:

  STATIC  (per-LGA, from data/lagos_lgas.json + scraped signals)
      - elevation (normalised & inverted: low land = higher risk)
      - drainage_quality        (inverted -> drainage_deficit)
      - lagoon_ocean_proximity  (tidal / riverine exposure)
      - historical_flood_frequency
      - terrain_lowlying
      - imperviousness          (runoff generation)

  DYNAMIC (weather-driven, from Open-Meteo at inference / synthesised in training)
      - rain_forecast_24h_mm    (rain expected next 24h)
      - rain_last_72h_mm        (antecedent wetness -> saturated ground)
      - rain_intensity_mmph     (peak hourly intensity -> flash-flood driver)

`FEATURE_ORDER` is the single source of truth for column order so the model,
the trainer and the API can never disagree.
"""
from __future__ import annotations

import math
from typing import Dict

FEATURE_ORDER = [
    "elevation_deficit",
    "drainage_deficit",
    "lagoon_ocean_proximity",
    "historical_flood_frequency",
    "terrain_lowlying",
    "imperviousness",
    "rain_forecast_24h_norm",
    "rain_last_72h_norm",
    "rain_intensity_norm",
]

# Reference maxima used to normalise rainfall into 0-1. Chosen from Lagos
# climatology: a very heavy rain day tops out around 120mm; 3-day antecedent
# totals of ~250mm indicate saturated ground; >30mm/h is an extreme burst.
RAIN_24H_MAX = 120.0
RAIN_72H_MAX = 250.0
RAIN_INTENSITY_MAX = 40.0

# Highest LGA elevation in the dataset (Alimosho ~77m) used to invert elevation.
ELEVATION_MAX = 80.0


def _clip01(x: float) -> float:
    return 0.0 if x < 0 else 1.0 if x > 1 else x


def build_feature_vector(lga: Dict, weather: Dict) -> Dict[str, float]:
    """Turn an LGA profile + a weather dict into the model's feature dict.

    weather keys expected: rain_forecast_24h_mm, rain_last_72h_mm, rain_intensity_mmph
    """
    elevation = lga.get("avg_elevation_m", 20.0)
    elevation_deficit = _clip01(1.0 - (elevation / ELEVATION_MAX))

    feats = {
        "elevation_deficit": elevation_deficit,
        "drainage_deficit": _clip01(1.0 - lga.get("drainage_quality", 0.4)),
        "lagoon_ocean_proximity": _clip01(lga.get("lagoon_ocean_proximity", 0.3)),
        "historical_flood_frequency": _clip01(lga.get("historical_flood_frequency", 0.4)),
        "terrain_lowlying": _clip01(lga.get("terrain_lowlying", 0.4)),
        "imperviousness": _clip01(lga.get("imperviousness", 0.6)),
        "rain_forecast_24h_norm": _clip01(weather.get("rain_forecast_24h_mm", 0.0) / RAIN_24H_MAX),
        "rain_last_72h_norm": _clip01(weather.get("rain_last_72h_mm", 0.0) / RAIN_72H_MAX),
        "rain_intensity_norm": _clip01(weather.get("rain_intensity_mmph", 0.0) / RAIN_INTENSITY_MAX),
    }
    return feats


def vector_list(feats: Dict[str, float]) -> list[float]:
    """Ordered feature list for the sklearn model."""
    return [feats[k] for k in FEATURE_ORDER]


def static_susceptibility(feats: Dict[str, float]) -> float:
    """Per-LGA static flood susceptibility (0-1), independent of weather."""
    return _clip01(
        0.24 * feats["elevation_deficit"]
        + 0.20 * feats["drainage_deficit"]
        + 0.16 * feats["lagoon_ocean_proximity"]
        + 0.18 * feats["historical_flood_frequency"]
        + 0.14 * feats["terrain_lowlying"]
        + 0.08 * feats["imperviousness"]
    )


def _sigmoid(z: float) -> float:
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    ez = math.exp(z)
    return ez / (1.0 + ez)


def physical_flood_score(feats: Dict[str, float]) -> float:
    """A physically-motivated flood probability in 0-1 (logistic form).

    Used to generate training labels (the ML model then learns to approximate and
    generalise this relationship from noisy samples) and as the heuristic fallback
    before a model is trained. Encodes documented Lagos flood mechanics:

      * Rain is the trigger; terrain/drainage susceptibility is an INDEPENDENT
        amplifier (its own coefficient), so two areas under identical rain get
        different risk.
      * Saturated ground (antecedent rain) and burst intensity raise the odds.
      * An interaction term lets highly susceptible, low-lying areas flood at
        lower rainfall than well-drained high ground.
    """
    rain = feats["rain_forecast_24h_norm"]
    susc = static_susceptibility(feats)

    z = (
        -3.1
        + 3.0 * rain
        + 1.3 * feats["rain_last_72h_norm"]
        + 1.1 * feats["rain_intensity_norm"]
        + 2.5 * susc
        + 2.2 * rain * susc  # interaction: vulnerable land + water
    )
    return _clip01(_sigmoid(z))


def risk_category(probability: float) -> str:
    if probability >= 0.75:
        return "Severe"
    if probability >= 0.55:
        return "High"
    if probability >= 0.35:
        return "Moderate"
    if probability >= 0.15:
        return "Low"
    return "Minimal"
