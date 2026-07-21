"""
Road network, road-closure risk, and flood-aware routing.

Loads the Lagos road graph (data/lagos_roads.json) and, given a live
per-LGA flood-risk map, computes:

  * segment_risk : combines each road's PCI (condition) with its LGA's flood
                   risk into a closure-risk score + plain-language reason.
  * route        : Dijkstra shortest path twice —
                       "fastest"     = minimise travel time only
                       "recommended" = minimise travel time weighted by
                                       closure risk (avoids flooded / broken roads)
                   then reports the difference and which risky roads were avoided.

The flood-risk map is supplied by the API layer (computed from the ML model +
live Open-Meteo rainfall), so routing responds to real current conditions.
"""
from __future__ import annotations

import heapq
import json
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

DATA_FILE = Path(__file__).resolve().parent / "data" / "lagos_roads.json"

# travel speed (km/h) per road class -> used to turn length into a time cost
SPEED_KMPH = {"highway": 45, "arterial": 25, "local": 18}

# How strongly closure risk penalises a road when choosing the safe route.
# weight = base_minutes * (1 + ROUTE_RISK_WEIGHT * closure_score)
ROUTE_RISK_WEIGHT = 3.0


def _clip01(x: float) -> float:
    return 0.0 if x < 0 else 1.0 if x > 1 else x


class RoadNetwork:
    def __init__(self) -> None:
        raw = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        self.meta = raw.get("meta", {})
        self.nodes: Dict[str, Dict] = {n["id"]: n for n in raw["nodes"]}
        self.segments: List[Dict] = raw["segments"]
        # adjacency: node_id -> list of (neighbour_id, segment)
        self.adj: Dict[str, List[Tuple[str, Dict]]] = {nid: [] for nid in self.nodes}
        for seg in self.segments:
            self.adj[seg["from"]].append((seg["to"], seg))
            self.adj[seg["to"]].append((seg["from"], seg))

    # ---------------------------------------------------------------- costs
    @staticmethod
    def base_minutes(seg: Dict) -> float:
        speed = SPEED_KMPH.get(seg["road_class"], 25)
        return seg["length_km"] / speed * 60.0

    @staticmethod
    def segment_risk(seg: Dict, flood_map: Dict[str, float]) -> Dict:
        """Closure-risk assessment for one road segment given live flood risk."""
        flood = _clip01(flood_map.get(seg["lga"], 0.4))
        pci = seg["pci"]
        pci_deficit = _clip01((100 - pci) / 100.0)

        # Flooding is the trigger; a poor surface amplifies how badly it fails.
        flood_component = flood * (0.4 + 0.6 * pci_deficit)
        closure_score = _clip01(0.30 * pci_deficit + 0.70 * flood_component)

        # Plan rule: flagged when HIGH flood-risk zone AND already-poor condition.
        flagged = flood >= 0.5 and pci < 50

        if closure_score >= 0.6:
            level = "HIGH"
        elif closure_score >= 0.35:
            level = "MEDIUM"
        else:
            level = "LOW"

        cond = (
            "very poor" if pci < 40 else "poor" if pci < 55 else "fair" if pci < 70 else "good"
        )
        if flagged:
            reason = (
                f"{cond.capitalize()} road (PCI {pci}) inside a high flood-risk zone "
                f"({seg['lga']}, {flood*100:.0f}% flood risk) — likely to become "
                f"impassable if rain continues."
            )
        elif closure_score >= 0.35:
            reason = (
                f"{cond.capitalize()} surface (PCI {pci}) with elevated flood risk in "
                f"{seg['lga']} ({flood*100:.0f}%) — expect delays / ponding."
            )
        elif flood >= 0.5:
            reason = (
                f"High flood risk in {seg['lga']} ({flood*100:.0f}%) but the road "
                f"surface is {cond} (PCI {pci}) — usable with caution."
            )
        else:
            reason = f"Low closure risk (PCI {pci}, {seg['lga']} flood risk {flood*100:.0f}%)."

        return {
            "segment_id": seg["id"],
            "name": seg["name"],
            "lga": seg["lga"],
            "pci": pci,
            "road_class": seg["road_class"],
            "length_km": seg["length_km"],
            "flood_risk": round(flood, 3),
            "closure_score": round(closure_score, 3),
            "closure_level": level,
            "flagged": flagged,
            "reason": reason,
            "from": seg["from"],
            "to": seg["to"],
        }

    def segments_assessed(self, flood_map: Dict[str, float], lga: Optional[str] = None) -> List[Dict]:
        out = []
        for seg in self.segments:
            if lga and seg["lga"].lower() != lga.lower():
                continue
            out.append(self.segment_risk(seg, flood_map))
        return out

    # ---------------------------------------------------------------- routing
    def _dijkstra(self, start: str, goal: str, weight: Callable[[Dict], float]):
        dist = {start: 0.0}
        prev: Dict[str, Tuple[str, Dict]] = {}
        pq: List[Tuple[float, str]] = [(0.0, start)]
        visited = set()
        while pq:
            d, u = heapq.heappop(pq)
            if u in visited:
                continue
            visited.add(u)
            if u == goal:
                break
            for v, seg in self.adj[u]:
                if v in visited:
                    continue
                nd = d + weight(seg)
                if nd < dist.get(v, float("inf")):
                    dist[v] = nd
                    prev[v] = (u, seg)
                    heapq.heappush(pq, (nd, v))
        if goal not in prev and goal != start:
            return None
        # reconstruct
        node_path = [goal]
        seg_path: List[Dict] = []
        cur = goal
        while cur != start:
            p, seg = prev[cur]
            seg_path.append(seg)
            node_path.append(p)
            cur = p
        node_path.reverse()
        seg_path.reverse()
        return node_path, seg_path

    def _summarize(self, node_path: List[str], seg_path: List[Dict], flood_map: Dict) -> Dict:
        total_min = sum(self.base_minutes(s) for s in seg_path)
        total_km = sum(s["length_km"] for s in seg_path)
        assessed = [self.segment_risk(s, flood_map) for s in seg_path]
        max_closure = max((a["closure_score"] for a in assessed), default=0.0)
        flagged = [a for a in assessed if a["flagged"]]
        return {
            "nodes": [
                {"id": nid, "name": self.nodes[nid]["name"],
                 "lat": self.nodes[nid]["lat"], "lon": self.nodes[nid]["lon"]}
                for nid in node_path
            ],
            "segments": assessed,
            "total_time_min": round(total_min, 1),
            "total_distance_km": round(total_km, 1),
            "max_closure_score": round(max_closure, 3),
            "flagged_count": len(flagged),
        }

    def route(self, start: str, goal: str, flood_map: Dict[str, float]) -> Dict:
        if start not in self.nodes or goal not in self.nodes:
            raise KeyError("unknown node id")
        if start == goal:
            raise ValueError("origin and destination are the same")

        fast = self._dijkstra(start, goal, self.base_minutes)
        rec = self._dijkstra(
            start,
            goal,
            lambda s: self.base_minutes(s) * (1 + ROUTE_RISK_WEIGHT * self.segment_risk(s, flood_map)["closure_score"]),
        )
        if fast is None or rec is None:
            raise ValueError("no route between these points")

        fast_sum = self._summarize(fast[0], fast[1], flood_map)
        rec_sum = self._summarize(rec[0], rec[1], flood_map)

        same = [n["id"] for n in fast_sum["nodes"]] == [n["id"] for n in rec_sum["nodes"]]
        extra_min = round(rec_sum["total_time_min"] - fast_sum["total_time_min"], 1)

        # roads the recommended route avoided that the fastest route would use
        rec_ids = {s["segment_id"] for s in rec_sum["segments"]}
        avoided = [
            s for s in fast_sum["segments"]
            if s["segment_id"] not in rec_ids and s["closure_score"] >= 0.35
        ]

        if same:
            advisory = (
                "The fastest route is also the safest right now — no high-closure-risk "
                "roads to avoid."
            )
        elif avoided:
            names = ", ".join(a["name"] for a in avoided[:3])
            advisory = (
                f"Recommended route avoids {len(avoided)} higher-risk road(s) "
                f"(e.g. {names}) for about {abs(extra_min):.0f} min extra travel."
            )
        else:
            advisory = (
                f"Recommended route is marginally safer for about {abs(extra_min):.0f} "
                f"min difference."
            )

        return {
            "origin": {"id": start, "name": self.nodes[start]["name"]},
            "destination": {"id": goal, "name": self.nodes[goal]["name"]},
            "recommended": rec_sum,
            "fastest": fast_sum,
            "routes_identical": same,
            "extra_minutes_for_safety": extra_min,
            "avoided_roads": avoided,
            "advisory": advisory,
        }

    def node_list(self) -> List[Dict]:
        return [
            {"id": n["id"], "name": n["name"], "lga": n["lga"],
             "lat": n["lat"], "lon": n["lon"]}
            for n in self.nodes.values()
        ]


network = RoadNetwork()
