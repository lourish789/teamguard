"""
Train the Lagos flood-risk model.

Because there is no openly available labelled dataset of "road X flooded on day Y"
for all 20 Lagos LGAs, we train on samples generated from documented static
susceptibility factors (elevation, drainage, lagoon proximity, historical flood
frequency, terrain, imperviousness) combined with realistic Lagos rainfall
scenarios. Labels come from a physically-motivated risk function
(`features.physical_flood_score`) plus stochastic noise, so the model must learn
a smooth, generalising decision boundary rather than memorising the formula.

At inference time the SAME feature pipeline is fed REAL rainfall from Open-Meteo,
so the learned relationship transfers to live conditions.

Run:  python -m app.ml.train_model
Output: data/flood_model.joblib  (+ prints a validation report)
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.inspection import permutation_importance
from sklearn.metrics import classification_report, roc_auc_score
from sklearn.model_selection import train_test_split
import joblib

from app.ml.features import (
    FEATURE_ORDER,
    build_feature_vector,
    physical_flood_score,
    vector_list,
)

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
LGAS_FILE = DATA_DIR / "lagos_lgas.json"
SIGNALS_FILE = DATA_DIR / "scraped_signals.json"
MODEL_FILE = DATA_DIR / "flood_model.joblib"

RNG = np.random.default_rng(42)
N_SAMPLES = 20000


def load_lgas() -> list[dict]:
    lgas = json.loads(LGAS_FILE.read_text(encoding="utf-8"))["lgas"]
    # Blend scraped reporting signal into historical_flood_frequency if present.
    if SIGNALS_FILE.exists():
        try:
            signals = json.loads(SIGNALS_FILE.read_text(encoding="utf-8"))
            norm = signals.get("normalized_report_signal", {})
            for lga in lgas:
                s = norm.get(lga["name"], 0.0)
                if s > 0:
                    base = lga["historical_flood_frequency"]
                    lga["historical_flood_frequency"] = round(0.7 * base + 0.3 * s, 3)
            print(f"[train] blended scraped signals from {SIGNALS_FILE.name}")
        except Exception as exc:  # noqa: BLE001
            print(f"[train] could not use scraped signals: {exc}")
    return lgas


def sample_rainfall() -> dict:
    """Draw a plausible Lagos rainfall scenario.

    Mix of dry spells, ordinary rain and heavy/extreme events so the model sees
    the full range. Rain-day probability ~0.55 reflects wet-season conditions.
    """
    roll = RNG.random()
    if roll < 0.15:  # fully dry day: Open-Meteo returns exact zeros all dry season
        f24, p72, intensity = 0.0, 0.0, 0.0
    elif roll < 0.45:  # dry / trace
        f24 = RNG.uniform(0, 3)
        p72 = RNG.uniform(0, 15)
        intensity = RNG.uniform(0, 2)
    else:
        # heavy-tailed rainfall
        f24 = min(RNG.gamma(2.0, 14.0), 200)
        p72 = min(f24 * RNG.uniform(0.6, 2.2) + RNG.uniform(0, 40), 350)
        intensity = min(f24 * RNG.uniform(0.15, 0.5) + RNG.uniform(0, 3), 60)
    return {
        "rain_forecast_24h_mm": f24,
        "rain_last_72h_mm": p72,
        "rain_intensity_mmph": intensity,
    }


def build_dataset(lgas: list[dict]):
    X, y = [], []
    for _ in range(N_SAMPLES):
        lga = lgas[RNG.integers(len(lgas))]
        weather = sample_rainfall()
        feats = build_feature_vector(lga, weather)
        prob = physical_flood_score(feats)  # already a probability (logistic)
        # Add mild noise then Bernoulli-sample the label so the boundary is fuzzy.
        noisy = np.clip(prob + RNG.normal(0, 0.05), 0, 1)
        label = 1 if RNG.random() < noisy else 0
        X.append(vector_list(feats))
        y.append(label)
    return np.array(X), np.array(y)


def main() -> None:
    lgas = load_lgas()
    X, y = build_dataset(lgas)
    print(f"[train] dataset: {X.shape[0]} samples, flood rate = {y.mean():.3f}")

    X_tr, X_te, y_tr, y_te = train_test_split(X, y, test_size=0.2, random_state=0, stratify=y)

    # Every feature can only raise flood risk (more rain, lower ground, worse
    # drainage...). Enforcing that stops the trees from inventing high risk in
    # sparsely sampled corners, e.g. 0 mm rain everywhere used to score ~95%.
    model = HistGradientBoostingClassifier(
        max_iter=200,
        max_depth=3,
        learning_rate=0.08,
        monotonic_cst=[1] * len(FEATURE_ORDER),
        random_state=0,
    )
    model.fit(X_tr, y_tr)

    proba = model.predict_proba(X_te)[:, 1]
    auc = roc_auc_score(y_te, proba)
    print(f"[train] hold-out ROC-AUC = {auc:.4f}")
    print(classification_report(y_te, (proba >= 0.5).astype(int), digits=3))

    perm = permutation_importance(
        model, X_te, y_te, scoring="roc_auc", n_repeats=5, random_state=0
    )
    importances = dict(
        sorted(
            zip(FEATURE_ORDER, perm.importances_mean.round(4)),
            key=lambda kv: kv[1],
            reverse=True,
        )
    )
    print("[train] feature importances (permutation, drop in ROC-AUC):")
    for k, v in importances.items():
        print(f"        {k:28s} {v}")

    joblib.dump(
        {
            "model": model,
            "feature_order": FEATURE_ORDER,
            "roc_auc": float(auc),
            "n_samples": int(X.shape[0]),
        },
        MODEL_FILE,
    )
    print(f"[train] saved model -> {MODEL_FILE}")


if __name__ == "__main__":
    main()
