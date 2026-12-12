"""Forecasting evaluator and DB/API checks (Spec Phase B)."""
from __future__ import annotations

import math
from datetime import date

import pandas as pd
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.database import SessionLocal
from app.forecasting.evaluator import evaluate_forecast
from app.main import app
from app.models import ForecastRun, Store

client = TestClient(app)


def test_evaluator_no_nan_on_zero_actuals():
    df = pd.DataFrame({
        "ds": ["2026-10-01", "2026-11-05", "2026-11-08"],
        "y": [0.0, 0.0, 10.0],
        "yhat": [1.0, 2.0, 8.0],
    })
    metrics = evaluate_forecast(df)
    for k, v in metrics.items():
        if isinstance(v, float):
            assert not math.isnan(v) and not math.isinf(v), f"{k} was {v}"
    assert metrics["n_test_days"] == 3
    assert metrics["n_diwali_days"] == 2


def test_forecast_runs_and_api_p001():
    db = SessionLocal()
    try:
        store = db.execute(select(Store).where(Store.name == "Ghaziabad Central")).scalar_one()
        p_count = db.execute(
            select(func.count(ForecastRun.id)).where(
                ForecastRun.store_id == store.id, ForecastRun.model_name == "prophet"
            )
        ).scalar()
        l_count = db.execute(
            select(func.count(ForecastRun.id)).where(
                ForecastRun.store_id == store.id, ForecastRun.model_name == "lightgbm"
            )
        ).scalar()
        assert p_count == 60
        assert l_count == 60
    finally:
        db.close()

    login = client.post("/api/v1/auth/login", json={"email": "owner@kirana.in", "password": "kirana123"})
    assert login.status_code == 200
    token = login.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    res = client.get("/api/v1/forecast/P001?days=91&start_date=2026-09-01", headers=headers)
    assert res.status_code == 200
    body = res.json()
    assert body["sku"] == "P001"
    assert body["confidence_interval"]["lower"] is not None
    assert body["confidence_interval"]["upper"] is not None
    assert len(body["daily"]) >= 60

    sep = [d["yhat"] for d in body["daily"] if d["ds"].startswith("2026-09")]
    diwali = [d["yhat"] for d in body["daily"] if "2026-11-01" <= d["ds"] <= "2026-11-11"]
    assert sum(diwali) / len(diwali) > sum(sep) / len(sep)
