"""
Lagos Flood-Risk AI — FastAPI backend.

Endpoints
  GET  /api/health                       service + model status
  GET  /api/lgas                          list all 20 LGAs (summary)
  GET  /api/lgas/{name}                   full profile for one LGA
  GET  /api/geocode?q=...                 geocode a road/place name (Nominatim)
  GET  /api/risk?location=...             flood risk for a place/road/LGA (text)
  GET  /api/risk?lat=..&lon=..            flood risk for a coordinate
  GET  /api/risk/all                      flood risk for all 20 LGAs (map layer)

Serves the frontend (../frontend) at /.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Optional

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import time

from app.lga_repo import repo
from app.ml.predict import predict_risk
from app.roads import network
from app.schemas import LGASummary, RiskResponse
from app.weather import get_rainfall_features


def simple_level(score: float) -> tuple[str, str]:
    """Map a 0-100 flood score to the plan's 3-tier marker (level, colour)."""
    if score >= 65:
        return "HIGH", "#dc2626"      # red
    if score >= 34:
        return "MEDIUM", "#f59e0b"    # yellow
    return "LOW", "#10b981"           # green


# Live per-LGA flood-risk map, cached so road/route endpoints don't re-hit the
# weather API on every call.
_FLOOD_CACHE: dict = {"ts": 0.0, "map": {}}
_FLOOD_TTL = 600  # seconds

app = FastAPI(
    title="Lagos Flood-Risk AI",
    version="1.0.0",
    description="Predicts whether roads in Lagos LGAs are likely to flood, using "
    "documented terrain/drainage susceptibility + live rainfall from Open-Meteo.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"


# --------------------------------------------------------------------------- #
# Core helpers
# --------------------------------------------------------------------------- #
async def _risk_for_lga(lga: dict, query: str, matched_hotspot: Optional[str]) -> dict:
    weather = await get_rainfall_features(lga["lat"], lga["lon"])
    result = predict_risk(lga, weather)
    level, color = simple_level(result["risk_score"])
    return {
        "query": query,
        "lga": lga["name"],
        "latitude": lga["lat"],
        "longitude": lga["lon"],
        "matched_hotspot": matched_hotspot,
        "flood_probability": result["flood_probability"],
        "risk_score": result["risk_score"],
        "risk_category": result["risk_category"],
        "simple_level": level,
        "color": color,
        "top_factors": result["top_factors"],
        "explanation": result["explanation"],
        "weather": weather,
        "model": result["model"],
    }


async def flood_risk_map(force: bool = False) -> dict:
    """{lga_name: flood_probability 0-1} using live rainfall, cached for _FLOOD_TTL."""
    now = time.time()
    if not force and _FLOOD_CACHE["map"] and now - _FLOOD_CACHE["ts"] < _FLOOD_TTL:
        return _FLOOD_CACHE["map"]

    async def one(l: dict):
        weather = await get_rainfall_features(l["lat"], l["lon"])
        return l["name"], predict_risk(l, weather)["flood_probability"]

    pairs = await asyncio.gather(*[one(l) for l in repo.all()])
    _FLOOD_CACHE.update(ts=now, map=dict(pairs))
    return _FLOOD_CACHE["map"]


async def geocode(q: str) -> Optional[dict]:
    """Geocode a free-text place within Lagos via OpenStreetMap Nominatim."""
    params = {
        "q": f"{q}, Lagos, Nigeria",
        "format": "json",
        "limit": 1,
        "countrycodes": "ng",
    }
    headers = {"User-Agent": "lagos-flood-ai/1.0 (research)"}
    try:
        async with httpx.AsyncClient(timeout=15, headers=headers) as client:
            r = await client.get("https://nominatim.openstreetmap.org/search", params=params)
            r.raise_for_status()
            data = r.json()
        if not data:
            return None
        top = data[0]
        return {
            "lat": float(top["lat"]),
            "lon": float(top["lon"]),
            "display_name": top.get("display_name", q),
        }
    except Exception:  # noqa: BLE001
        return None


# --------------------------------------------------------------------------- #
# API routes
# --------------------------------------------------------------------------- #
@app.get("/api/health")
async def health():
    from app.ml.predict import _load

    model = _load()
    return {
        "status": "ok",
        "model_loaded": model is not None,
        "model": "gradient-boosting" if model is not None else "heuristic-fallback",
        "lga_count": len(repo.all()),
    }


@app.get("/api/lgas", response_model=list[LGASummary])
async def list_lgas():
    return [
        LGASummary(
            name=l["name"],
            latitude=l["lat"],
            longitude=l["lon"],
            base_risk=l["base_risk"],
            avg_elevation_m=l["avg_elevation_m"],
            hotspots=l.get("hotspots", []),
        )
        for l in repo.all()
    ]


@app.get("/api/lgas/{name}")
async def get_lga(name: str):
    lga = repo.get(name)
    if not lga:
        raise HTTPException(404, f"LGA '{name}' not found")
    return lga


@app.get("/api/geocode")
async def geocode_endpoint(q: str = Query(..., min_length=2)):
    hit = await geocode(q)
    if not hit:
        raise HTTPException(404, f"Could not geocode '{q}'")
    return hit


@app.get("/api/risk", response_model=RiskResponse)
async def risk(
    location: Optional[str] = Query(None, description="Road / area / LGA name"),
    lat: Optional[float] = Query(None, ge=4.0, le=8.0),
    lon: Optional[float] = Query(None, ge=2.0, le=5.0),
):
    # Coordinate path
    if lat is not None and lon is not None:
        lga = repo.nearest(lat, lon)
        return await _risk_for_lga(lga, f"{lat:.4f},{lon:.4f}", None)

    if not location:
        raise HTTPException(400, "Provide either 'location' or both 'lat' and 'lon'.")

    # 1) Try to resolve against known LGA / hotspot names.
    lga, hotspot = repo.resolve_text(location)
    if lga:
        return await _risk_for_lga(lga, location, hotspot)

    # 2) Fall back to geocoding the road name, then snap to nearest LGA.
    hit = await geocode(location)
    if hit:
        lga = repo.nearest(hit["lat"], hit["lon"])
        weather = await get_rainfall_features(hit["lat"], hit["lon"])
        result = predict_risk(lga, weather)
        level, color = simple_level(result["risk_score"])
        return {
            "query": location,
            "lga": lga["name"],
            "latitude": hit["lat"],
            "longitude": hit["lon"],
            "matched_hotspot": hit["display_name"],
            "flood_probability": result["flood_probability"],
            "risk_score": result["risk_score"],
            "risk_category": result["risk_category"],
            "simple_level": level,
            "color": color,
            "top_factors": result["top_factors"],
            "explanation": result["explanation"],
            "weather": weather,
            "model": result["model"],
        }

    raise HTTPException(
        404,
        f"Could not match '{location}' to a Lagos LGA. Try an LGA name "
        "(e.g. 'Kosofe') or a known area (e.g. 'Mile 12').",
    )


@app.get("/api/risk/all")
async def risk_all():
    """Flood risk for all 20 LGAs — powers the map heat layer / dashboard."""
    lgas = repo.all()
    results = await asyncio.gather(
        *[_risk_for_lga(l, l["name"], None) for l in lgas]
    )
    results.sort(key=lambda r: r["risk_score"], reverse=True)
    # Warm the shared flood cache so /api/route & /api/closures reuse it.
    _FLOOD_CACHE.update(
        ts=time.time(), map={r["lga"]: r["flood_probability"] for r in results}
    )
    highest = results[0] if results else None
    return {
        "count": len(results),
        "results": results,
        "highest_risk": (
            {"lga": highest["lga"], "risk_score": highest["risk_score"],
             "simple_level": highest["simple_level"], "color": highest["color"],
             "explanation": highest["explanation"]}
            if highest else None
        ),
    }


# --------------------------------------------------------------------------- #
# Roads, closures & flood-aware routing
# --------------------------------------------------------------------------- #
@app.get("/api/nodes")
async def nodes():
    """Routable junctions (populate route planner dropdowns)."""
    return network.node_list()


@app.get("/api/roads/segments")
async def road_segments(lga: Optional[str] = Query(None, description="Filter by LGA")):
    """Road segments with live closure-risk assessment (optionally one LGA)."""
    fmap = await flood_risk_map()
    segs = network.segments_assessed(fmap, lga)
    segs.sort(key=lambda s: s["closure_score"], reverse=True)
    return {"count": len(segs), "segments": segs}


@app.get("/api/closures")
async def closures():
    """All roads at MEDIUM+ closure risk, flagged ones first (city-wide advisory)."""
    fmap = await flood_risk_map()
    segs = [s for s in network.segments_assessed(fmap) if s["closure_level"] != "LOW"]
    segs.sort(key=lambda s: (s["flagged"], s["closure_score"]), reverse=True)
    return {
        "flagged_count": sum(1 for s in segs if s["flagged"]),
        "at_risk_count": len(segs),
        "segments": segs,
    }


@app.get("/api/route")
async def route(
    from_id: str = Query(..., description="origin node id (see /api/nodes)"),
    to_id: str = Query(..., description="destination node id"),
):
    """Recommended (flood-aware) vs fastest route between two junctions."""
    fmap = await flood_risk_map()
    try:
        return network.route(from_id, to_id, fmap)
    except KeyError:
        raise HTTPException(404, "Unknown node id. See /api/nodes for valid ids.")
    except ValueError as exc:
        raise HTTPException(400, str(exc))


# --------------------------------------------------------------------------- #
# Frontend (mounted last so /api/* wins)
# --------------------------------------------------------------------------- #
@app.get("/")
async def index():
    idx = FRONTEND_DIR / "index.html"
    if idx.exists():
        return FileResponse(idx)
    return {"message": "Lagos Flood-Risk AI API. See /docs for the API."}


if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
