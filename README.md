# 🌊 Lagos Flood-Risk AI

An AI system that predicts whether **roads across Lagos, Nigeria are likely to
flood** — for any of the state's **20 Local Government Areas (LGAs)** — combines
that with **road condition (PCI)** to flag **road-closure risk**, and then
recommends the **safest route** (not just the fastest) around the danger.

Ask *"Will Mile 12 flood?"* → get a risk score (0–100), LOW/MEDIUM/HIGH level,
contributing factors and a plain-language explanation. Ask *"Mile 12 → CMS"* →
get a route that **avoids roads likely to flood or fail**, with the exact roads
it avoided and why. Plus a live risk map + closure watch-list for all 20 LGAs.

### What it does (pipeline)
1. **Flood risk per LGA** — terrain/drainage susceptibility × live rainfall → score + LOW/MEDIUM/HIGH.
2. **Road-closure risk per segment** — each road's PCI (condition) × its LGA's flood risk → flagged when a *poor road* sits in a *high flood-risk zone*, with a plain-language reason.
3. **Flood-aware routing** — Dijkstra run twice (fastest vs risk-weighted); recommends the safer path and reports the roads avoided + extra travel time.
4. **Frontend** — banner for the current highest-risk zone, green/yellow/red LGA map, click-through road lists, a closure watch-list, and a route planner that draws both routes on the map.

![architecture](https://img.shields.io/badge/stack-FastAPI%20%2B%20scikit--learn%20%2B%20Leaflet-blue)

---

## Why it works this way

Flooding is driven by **two things**: how much water arrives (rainfall) and how
badly the land handles it (elevation, drainage, proximity to the lagoon/ocean,
history of flooding, imperviousness). The system models both:

| Layer | Source |
|-------|--------|
| **Static susceptibility** (per LGA) | NIHSA Annual Flood Outlook, Lagos geospatial flood-vulnerability studies, reported elevation (Alimosho ≈77 m highest → Lagos Island lowest), and documented flood hotspots. Encoded in [`backend/app/data/lagos_lgas.json`](backend/app/data/lagos_lgas.json). |
| **Live rainfall** (per query) | [Open-Meteo](https://open-meteo.com) — free, no API key. Forecast next 24 h, antecedent 72 h (saturated ground), and peak hourly intensity (flash-flood driver). |
| **Real reporting signal** | A scraper pulls live Lagos flood coverage (Google News RSS, ReliefWeb) and nudges each LGA's historical-flood weight toward observed reporting volume. |

### A note on training data honesty
There is **no open, labelled dataset** of "road X flooded on day Y" for every
Lagos LGA. So the model is trained on samples generated from the documented
susceptibility factors above × realistic Lagos rainfall scenarios, with labels
from a physically-motivated logistic risk function + stochastic noise. The model
learns a smooth, generalising boundary — and at **inference time it consumes real
Open-Meteo rainfall**, so the learned relationship transfers to live conditions.
The verification below shows it correctly ranks low-lying coastal LGAs above
high-ground ones under identical rain.

---

## Project structure

```
teamguard/
├── backend/
│   ├── app/
│   │   ├── main.py              # FastAPI app + endpoints (also serves frontend)
│   │   ├── weather.py           # Open-Meteo live rainfall features
│   │   ├── lga_repo.py          # loads 20 LGAs; resolves name/hotspot/coords
│   │   ├── roads.py             # road network, closure-risk, flood-aware routing
│   │   ├── schemas.py           # Pydantic request/response models
│   │   ├── scraper/
│   │   │   └── scrape_flood_data.py   # live flood-reporting scraper
│   │   ├── ml/
│   │   │   ├── features.py      # feature engineering + risk physics
│   │   │   ├── train_model.py   # trains GradientBoosting -> flood_model.joblib
│   │   │   └── predict.py       # inference + explanations
│   │   └── data/
│   │       ├── lagos_lgas.json  # curated 20-LGA susceptibility dataset
│   │       └── lagos_roads.json # road network: nodes + segments with PCI
│   ├── requirements.txt
│   └── run.ps1                  # one-shot setup + run (Windows)
└── frontend/
    ├── index.html              # dashboard shell
    ├── styles.css              # dark UI
    └── app.js                  # Leaflet map + search + result card
```

---

## Quick start

### Windows (one command)
```powershell
cd backend
./run.ps1
```

### Manual / cross-platform
```bash
cd backend
pip install -r requirements.txt

# 1. (optional) refresh real flood-reporting signal — needs internet
python -m app.scraper.scrape_flood_data

# 2. train the model  -> app/data/flood_model.joblib
python -m app.ml.train_model

# 3. run API + frontend
python -m uvicorn app.main:app --port 8000
```

Then open **http://127.0.0.1:8000** for the dashboard, or
**http://127.0.0.1:8000/docs** for the interactive API.

> The API runs even **before** training — it falls back to the physical
> heuristic (`model: "heuristic-fallback"`) until `flood_model.joblib` exists.

---

## API

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/api/health` | Service + model status |
| GET | `/api/lgas` | List all 20 LGAs (summary) |
| GET | `/api/lgas/{name}` | Full profile for one LGA |
| GET | `/api/geocode?q=` | Geocode a road/place (Nominatim) |
| GET | `/api/risk?location=Mile 12` | Flood risk for a road / area / LGA |
| GET | `/api/risk?lat=6.55&lon=3.40` | Flood risk for a coordinate |
| GET | `/api/risk/all` | Risk for all 20 LGAs + highest-risk banner |
| GET | `/api/nodes` | Routable junctions (route-planner dropdowns) |
| GET | `/api/roads/segments?lga=` | Road segments + live closure-risk (optionally one LGA) |
| GET | `/api/closures` | City-wide roads at elevated closure risk (flagged first) |
| GET | `/api/route?from_id=mile12&to_id=cms` | Recommended (flood-aware) vs fastest route |

### Example
```bash
curl "http://127.0.0.1:8000/api/risk?location=Victoria%20Island"
```
```jsonc
{
  "lga": "Eti-Osa",
  "matched_hotspot": "Victoria Island",
  "risk_score": 71.4,
  "risk_category": "High",
  "top_factors": [
    {"factor": "Proximity to lagoon / ocean (tidal exposure)", "contribution": 0.95},
    {"factor": "Low-lying terrain (low elevation)", "contribution": 0.96}
  ],
  "explanation": "Roads here are likely to flood. Main drivers: ...",
  "weather": {"rain_forecast_24h_mm": 42.0, "source": "open-meteo"},
  "model": "gradient-boosting"
}
```

Resolution order for `location`: exact LGA name → LGA substring → known hotspot
(e.g. *Mile 12 → Kosofe*, *Ajegunle → Ajeromi-Ifelodun*) → OpenStreetMap geocode
snapped to the nearest LGA.

---

## Road-closure risk & safe routing

**Closure risk** for each road segment blends its **PCI** (Pavement Condition
Index, 0–100) with its **LGA's live flood risk**:

```
pci_deficit     = (100 - PCI) / 100
flood_component = flood_risk * (0.4 + 0.6 * pci_deficit)
closure_score   = 0.30 * pci_deficit + 0.70 * flood_component      # 0–1
flagged         = flood_risk ≥ 0.5  AND  PCI < 50   # poor road + high flood zone
```

**Safe routing** runs Dijkstra twice between two junctions:
- **Fastest** — minimise travel time only.
- **Recommended** — minimise `time × (1 + 3·closure_score)`, so flooded/broken roads are avoided.

The API returns both, the extra minutes for safety, and the exact roads avoided.
Verified example (mainland corridor flooded, Third Mainland approach dry):

```
Anthony → CMS
  FASTEST   : Anthony › Ojuelegba › Surulere › Costain › CMS      (21.3 min)
  RECOMMEND : Anthony › Gbagada › Oworonshoki › CMS                (27.5 min)
  → avoids 3 higher-risk roads (Ikorodu Rd Anthony–Ojuelegba, …) for +6 min
```

When nothing is flooded, the recommended route equals the fastest — rainfall
gates the risk, road condition shapes it.

## The 20 LGAs covered

Agege · Ajeromi-Ifelodun · Alimosho · Amuwo-Odofin · Apapa · Badagry · Epe ·
Eti-Osa · Ibeju-Lekki · Ifako-Ijaiye · Ikeja · Ikorodu · Kosofe · Lagos Island ·
Lagos Mainland · Mushin · Ojo · Oshodi-Isolo · Shomolu · Surulere

---

## Model verification

Under an **identical 55 mm rain scenario** applied to every LGA, the model ranks
by terrain exactly as the literature describes — low-lying coastal LGAs highest,
high-ground LGAs lowest:

```
87.0  Eti-Osa          ...     60.1  Ikeja
86.7  Apapa                    60.1  Agege
86.3  Lagos Island             59.3  Alimosho
86.3  Badagry                  55.7  Ifako-Ijaiye
```

In **dry conditions** (0 mm, as Open-Meteo reports all dry season) every LGA
drops to *Low/Minimal* — rainfall gates the risk, susceptibility shapes it. The
model is monotonic-constrained: more rain, lower ground or worse drainage can
only raise the score, never lower it. Hold-out ROC-AUC ≈ 0.75 (labels are
Bernoulli-sampled, so flooding is intentionally modelled as probabilistic).

---

## Data sources

- NIHSA **Annual Flood Outlook** (high/moderate flood-risk LGA classifications)
- *Geospatial Assessment of Flood Vulnerability Areas in Lagos Metropolis* (elevation & vulnerability)
- ReliefWeb — UN OCHA Lagos post-flood situation reports (2024)
- Documented flood-hotspot reporting (Pulse NG, Guardian NG, The Eagle Online)
- **Open-Meteo** — live rainfall/forecast API
- **OpenStreetMap / Nominatim** — geocoding & map tiles

## Disclaimer
This tool is for **guidance and planning only**. It does not replace official
warnings. Always follow **LASEMA / NEMA / NIHSA** advisories during flood events.
```
