"""
LGA repository + location resolution.

Loads the curated 20-LGA dataset and resolves a free-text query or a coordinate
to a specific LGA profile:

  * exact / fuzzy LGA name        ("kosofe", "eti osa")
  * neighbourhood / hotspot name  ("mile 12" -> Kosofe, "ajegunle" -> Ajeromi-Ifelodun)
  * lat/lon                       -> nearest LGA centroid (haversine)

Geocoding of arbitrary road names is handled in the API layer via Open-Meteo /
Nominatim; this module then snaps the resulting coordinate to an LGA.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Dict, List, Optional, Tuple

DATA_FILE = Path(__file__).resolve().parent / "data" / "lagos_lgas.json"


class LGARepository:
    def __init__(self) -> None:
        raw = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        self.lgas: List[Dict] = raw["lgas"]
        self.meta: Dict = raw.get("meta", {})
        self._by_name = {l["name"].lower(): l for l in self.lgas}

    def all(self) -> List[Dict]:
        return self.lgas

    def get(self, name: str) -> Optional[Dict]:
        return self._by_name.get(name.lower())

    def resolve_text(self, query: str) -> Tuple[Optional[Dict], Optional[str]]:
        """Resolve a text query to (lga, matched_hotspot)."""
        q = query.strip().lower()
        if not q:
            return None, None

        # 1) exact LGA name
        if q in self._by_name:
            return self._by_name[q], None

        # 2) LGA name substring (either direction)
        for name_l, lga in self._by_name.items():
            if q in name_l or name_l in q:
                return lga, None

        # 3) hotspot / neighbourhood match
        for lga in self.lgas:
            for hs in lga.get("hotspots", []):
                hs_l = hs.lower()
                if hs_l in q or q in hs_l:
                    return lga, hs

        # 4) token overlap with hotspots (handles "flooding on mile 12 road")
        tokens = set(q.replace(",", " ").split())
        best, best_hit, best_score = None, None, 0
        for lga in self.lgas:
            for hs in lga.get("hotspots", []):
                hs_tokens = set(hs.lower().split())
                overlap = len(tokens & hs_tokens)
                if overlap > best_score:
                    best, best_hit, best_score = lga, hs, overlap
        if best_score > 0:
            return best, best_hit
        return None, None

    def nearest(self, lat: float, lon: float) -> Dict:
        return min(self.lgas, key=lambda l: _haversine(lat, lon, l["lat"], l["lon"]))


def _haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


repo = LGARepository()
