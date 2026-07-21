# Lagos Flood-Risk AI — one-shot setup + run (Windows PowerShell)
# Usage:  .\run.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "==> Installing dependencies..." -ForegroundColor Cyan
pip install -q -r requirements.txt

Write-Host "==> Scraping flood signals (best-effort, needs internet)..." -ForegroundColor Cyan
try { python -m app.scraper.scrape_flood_data } catch { Write-Host "scraper skipped: $_" }

if (-not (Test-Path "app/data/flood_model.joblib")) {
    Write-Host "==> Training model..." -ForegroundColor Cyan
    python -m app.ml.train_model
} else {
    Write-Host "==> Model already trained (delete app/data/flood_model.joblib to retrain)." -ForegroundColor DarkGray
}

Write-Host "==> Starting server at http://127.0.0.1:8000 ..." -ForegroundColor Green
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
