"""
Flood-data scraper for Lagos State (20 LGAs).

Pulls publicly available flood reporting and cross-references the 20 Lagos LGAs
so we can build/refresh a real-world "flood signal" per LGA. Sources targeted:

  * ReliefWeb  (UN OCHA situation reports)         -> https://reliefweb.int
  * NEMA / NIHSA press coverage via Google News RSS
  * Nigerian news outlets (Punch, Guardian, Pulse) via their public RSS/search

The scraper is defensive: every source is optional. If the network is
unavailable (or a site changes markup / blocks the request) it logs a warning
and continues, so the pipeline never hard-fails. Whatever it manages to collect
is written to `data/scraped_signals.json`, which the training step reads to nudge
each LGA's `historical_flood_frequency` toward observed reporting volume.

Run:  python -m app.scraper.scrape_flood_data
"""
from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
LGAS_FILE = DATA_DIR / "lagos_lgas.json"
OUT_FILE = DATA_DIR / "scraped_signals.json"

# Neighbourhood/keyword aliases so a news article mentioning "Ajegunle" counts
# toward the Ajeromi-Ifelodun LGA, "Mile 12" toward Kosofe, etc.
ALIASES = {
    "Agege": ["agege", "oko-oba", "dopemu"],
    "Ajeromi-Ifelodun": ["ajeromi", "ifelodun", "ajegunle", "amukoko"],
    "Alimosho": ["alimosho", "ipaja", "ayobo", "egbeda", "akowonjo", "idimu"],
    "Amuwo-Odofin": ["amuwo", "odofin", "festac", "mile 2", "satellite town"],
    "Apapa": ["apapa", "ijora", "tin can", "wharf"],
    "Badagry": ["badagry", "ajara", "seme", "topo"],
    "Epe": ["epe", "ejinrin", "agbowa"],
    "Eti-Osa": ["eti-osa", "eti osa", "victoria island", "lekki", "ajah", "ikoyi", "chevron"],
    "Ibeju-Lekki": ["ibeju", "awoyaya", "lakowe", "eleko", "lekki-epe"],
    "Ifako-Ijaiye": ["ifako", "ijaiye", "ojokoro", "fagba"],
    "Ikeja": ["ikeja", "allen avenue", "opebi", "oregun", "ogba"],
    "Ikorodu": ["ikorodu", "owode-onirin", "agiliti", "ijede", "igbogbo", "owutu", "isawo"],
    "Kosofe": ["kosofe", "mile 12", "ketu", "ojota", "agboyi", "isheri"],
    "Lagos Island": ["lagos island", "marina", "idumota", "balogun"],
    "Lagos Mainland": ["lagos mainland", "ebute metta", "yaba", "oyingbo", "iddo"],
    "Mushin": ["mushin", "itire", "idi-oro", "ladipo"],
    "Ojo": ["ojo", "alaba", "iba", "okokomaiko"],
    "Oshodi-Isolo": ["oshodi", "isolo", "okota", "ejigbo", "mafoluku"],
    "Shomolu": ["shomolu", "somolu", "bariga", "pedro", "akoka"],
    "Surulere": ["surulere", "aguda", "adeniran ogunsanya", "lawanson", "ijeshatedo"],
}

# Public endpoints. Google News RSS is stable and does not require an API key.
NEWS_QUERIES = [
    "Lagos flood",
    "Lagos flooding rainfall",
    "Lagos NIHSA flood alert",
]
GOOGLE_NEWS_RSS = "https://news.google.com/rss/search?q={q}&hl=en-NG&gl=NG&ceid=NG:en"
RELIEFWEB_API = (
    "https://api.reliefweb.int/v1/reports?appname=lagos-flood-ai"
    "&query[value]=Lagos%20flood&query[fields][]=title&query[fields][]=body"
    "&limit=40&fields[include][]=title&fields[include][]=body"
)

USER_AGENT = "lagos-flood-ai-scraper/1.0 (research; contact: admin@example.com)"


def _log(msg: str) -> None:
    print(f"[scraper] {msg}", file=sys.stderr)


def _count_mentions(text: str, counts: dict[str, int]) -> None:
    low = text.lower()
    for lga, aliases in ALIASES.items():
        for alias in aliases:
            if alias in low:
                counts[lga] += 1
                break  # count an article once per LGA


def fetch_google_news(client: httpx.Client, counts: dict[str, int]) -> int:
    articles = 0
    for q in NEWS_QUERIES:
        url = GOOGLE_NEWS_RSS.format(q=q.replace(" ", "%20"))
        try:
            r = client.get(url, timeout=20)
            r.raise_for_status()
            soup = BeautifulSoup(r.text, "html.parser")
            for item in soup.find_all("item"):
                title = item.title.text if item.title else ""
                desc = item.description.text if item.description else ""
                _count_mentions(f"{title} {desc}", counts)
                articles += 1
        except Exception as exc:  # noqa: BLE001 - source is best-effort
            _log(f"google news '{q}' failed: {exc}")
    return articles


def fetch_reliefweb(client: httpx.Client, counts: dict[str, int]) -> int:
    reports = 0
    try:
        r = client.get(RELIEFWEB_API, timeout=25)
        r.raise_for_status()
        payload = r.json()
        for entry in payload.get("data", []):
            fields = entry.get("fields", {})
            text = f"{fields.get('title', '')} {fields.get('body', '')}"
            _count_mentions(text, counts)
            reports += 1
    except Exception as exc:  # noqa: BLE001
        _log(f"reliefweb failed: {exc}")
    return reports


def main() -> None:
    lga_names = [x["name"] for x in json.loads(LGAS_FILE.read_text(encoding="utf-8"))["lgas"]]
    counts: dict[str, int] = defaultdict(int)

    headers = {"User-Agent": USER_AGENT}
    n_articles = 0
    with httpx.Client(headers=headers, follow_redirects=True) as client:
        n_articles += fetch_google_news(client, counts)
        n_articles += fetch_reliefweb(client, counts)

    max_count = max(counts.values()) if counts else 0
    # Normalise 0-1 so training can blend it with the curated baseline.
    signals = {
        name: round(counts.get(name, 0) / max_count, 3) if max_count else 0.0
        for name in lga_names
    }

    out = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "articles_scanned": n_articles,
        "raw_mention_counts": dict(counts),
        "normalized_report_signal": signals,
        "note": (
            "normalized_report_signal is a 0-1 relative measure of how often each "
            "LGA appeared in scraped flood reporting. 0 means no reporting captured "
            "in this run (often just network unavailability), not zero real risk."
        ),
    }
    OUT_FILE.write_text(json.dumps(out, indent=2), encoding="utf-8")
    _log(f"scanned {n_articles} items; wrote {OUT_FILE}")
    if n_articles == 0:
        _log("No live data captured (offline?). Training will use curated baseline only.")


if __name__ == "__main__":
    main()
