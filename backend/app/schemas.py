"""Pydantic request/response models for the flood-risk API."""
from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field


class Factor(BaseModel):
    factor: str
    key: str
    contribution: float


class WeatherInfo(BaseModel):
    rain_forecast_24h_mm: float
    rain_last_72h_mm: float
    rain_intensity_mmph: float
    source: str
    error: Optional[str] = None
    note: Optional[str] = None


class RiskResponse(BaseModel):
    query: str
    lga: str
    latitude: float
    longitude: float
    matched_hotspot: Optional[str] = None
    flood_probability: float
    risk_score: float = Field(..., description="0-100 flood risk score")
    risk_category: str
    simple_level: str = Field(..., description="LOW / MEDIUM / HIGH (map colour tier)")
    color: str
    top_factors: List[Factor]
    explanation: str
    weather: WeatherInfo
    model: str


class LGASummary(BaseModel):
    name: str
    latitude: float
    longitude: float
    base_risk: str
    avg_elevation_m: float
    hotspots: List[str]


class PredictByCoordsRequest(BaseModel):
    latitude: float = Field(..., ge=4.0, le=8.0)
    longitude: float = Field(..., ge=2.0, le=5.0)
