"""
Inference wrapper around the trained flood-risk model.

Loads `data/flood_model.joblib` once (lazily) and exposes `predict_risk`, which
takes an LGA profile + a weather feature dict and returns a structured result:
probability, category, top contributing factors and a plain-language explanation.

If the model file is missing, it falls back to the physical score so the API
still works before training has run (with `model="heuristic-fallback"`).
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List

import joblib

from app.ml.features import (
    build_feature_vector,
    physical_flood_score,
    risk_category,
    vector_list,
    FEATURE_ORDER,
)

MODEL_FILE = Path(__file__).resolve().parents[1] / "data" / "flood_model.joblib"

_CACHE: Dict = {}

# Human-readable labels for factors, and whether they are static or dynamic.
FACTOR_LABELS = {
    "elevation_deficit": "Low-lying terrain (low elevation)",
    "drainage_deficit": "Poor / blocked drainage",
    "lagoon_ocean_proximity": "Proximity to lagoon / ocean (tidal exposure)",
    "historical_flood_frequency": "History of recurrent flooding",
    "terrain_lowlying": "Flat, water-pooling terrain",
    "imperviousness": "Dense concrete surfaces (fast runoff)",
    "rain_forecast_24h_norm": "Heavy rain forecast (next 24h)",
    "rain_last_72h_norm": "Already-saturated ground (recent rain)",
    "rain_intensity_norm": "Intense rainfall bursts (flash-flood risk)",
}


def _load():
    if "model" not in _CACHE and MODEL_FILE.exists():
        _CACHE.update(joblib.load(MODEL_FILE))
    return _CACHE.get("model")


def _top_factors(feats: Dict[str, float], k: int = 4) -> List[Dict]:
    ranked = sorted(feats.items(), key=lambda kv: kv[1], reverse=True)
    out = []
    for name, val in ranked:
        if val <= 0.05:
            continue
        out.append(
            {
                "factor": FACTOR_LABELS.get(name, name),
                "key": name,
                "contribution": round(float(val), 3),
            }
        )
        if len(out) >= k:
            break
    return out


def _explanation(category: str, factors: List[Dict], weather: Dict) -> str:
    rain = weather.get("rain_forecast_24h_mm", 0.0)
    lead = {
        "Severe": "Roads here are very likely to flood.",
        "High": "Roads here are likely to flood.",
        "Moderate": "Some road flooding is possible.",
        "Low": "Road flooding is unlikely but not impossible.",
        "Minimal": "Roads here are very unlikely to flood.",
    }.get(category, "")
    top = ", ".join(f["factor"].lower() for f in factors[:2]) or "local conditions"
    return f"{lead} Main drivers: {top}. Forecast rain next 24h: {rain:.0f} mm."


def predict_risk(lga: Dict, weather: Dict) -> Dict:
    feats = build_feature_vector(lga, weather)
    model = _load()

    if model is not None:
        proba = float(model.predict_proba([vector_list(feats)])[0][1])
        source = "gradient-boosting"
    else:
        proba = physical_flood_score(feats)
        source = "heuristic-fallback"

    category = risk_category(proba)
    factors = _top_factors(feats)
    return {
        "flood_probability": round(proba, 4),
        "risk_score": round(proba * 100, 1),
        "risk_category": category,
        "top_factors": factors,
        "explanation": _explanation(category, factors, weather),
        "model": source,
        "features": {k: round(v, 3) for k, v in feats.items()},
    }
