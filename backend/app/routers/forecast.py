"""Forecast API endpoints (Spec Step B4)."""
from __future__ import annotations

from datetime import date, timedelta
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user
from app.config import settings
from app.database import get_db
from app.models import Festival, Forecast, ForecastRun, Product, Sale, User

router = APIRouter(prefix="/api/v1/forecast", tags=["forecast"])


@router.get("/overview/summary")
def forecast_overview_summary(
    days: int = Query(default=7, ge=1, le=90),
    model: str = Query(default="prophet"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Aggregate 7-day forecast across all SKUs + model accuracy comparison."""
    as_of = date.fromisoformat(settings.DEFAULT_AS_OF_DATE)
    end_d = as_of + timedelta(days=days - 1)

    runs = db.execute(
        select(ForecastRun, Product.sku, Product.name, Product.category)
        .join(Product, Product.id == ForecastRun.product_id)
        .where(ForecastRun.store_id == current_user.store_id)
    ).all()

    prophet_runs = [r for r in runs if r[0].model_name == "prophet"]
    lgbm_runs = [r for r in runs if r[0].model_name == "lightgbm"]

    selected_runs = [r[0].id for r in runs if r[0].model_name == model]
    daily_agg = []
    if selected_runs:
        rows = db.execute(
            select(
                Forecast.forecast_date,
                func.sum(Forecast.predicted_qty).label("predicted"),
                func.sum(Forecast.lower_bound).label("lower"),
                func.sum(Forecast.upper_bound).label("upper"),
                func.sum(Forecast.actual_qty).label("actual"),
            )
            .where(
                Forecast.run_id.in_(selected_runs),
                Forecast.forecast_date >= as_of,
                Forecast.forecast_date <= end_d,
            )
            .group_by(Forecast.forecast_date)
            .order_by(Forecast.forecast_date.asc())
        ).all()
        daily_agg = [
            {
                "ds": r.forecast_date.isoformat(),
                "predicted": round(float(r.predicted or 0), 2),
                "lower": round(float(r.lower or 0), 2),
                "upper": round(float(r.upper or 0), 2),
                "actual": round(float(r.actual), 2) if r.actual is not None else None,
            }
            for r in rows
        ]

    # Per-SKU comparison
    p_map = {r[1]: r[0].metrics_json or {} for r in prophet_runs}
    l_map = {r[1]: r[0].metrics_json or {} for r in lgbm_runs}
    comparison = []
    for run, sku, name, cat in prophet_runs:
        pm = p_map.get(sku, {})
        lm = l_map.get(sku, {})
        comparison.append({
            "sku": sku,
            "name": name,
            "category": cat,
            "prophet_wape": pm.get("wape"),
            "prophet_diwali_wape": pm.get("diwali_wape"),
            "lightgbm_wape": lm.get("wape"),
            "lightgbm_diwali_wape": lm.get("diwali_wape"),
            "winner": "lightgbm" if (lm.get("wape") is not None and pm.get("wape") is not None and lm["wape"] < pm["wape"]) else "prophet",
        })

    return {
        "as_of": as_of.isoformat(),
        "days": days,
        "model": model,
        "daily_total": daily_agg,
        "model_comparison": comparison,
    }


@router.get("/{sku}")
def get_sku_forecast(
    sku: str,
    days: int = Query(default=21, ge=1, le=180),
    start_date: date | None = Query(default=None),
    model: str = Query(default="prophet"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return stored daily forecasts and confidence bounds for a SKU (never retrains)."""
    prod = db.execute(select(Product).where(Product.sku == sku)).scalar_one_or_none()
    if prod is None:
        raise HTTPException(status_code=404, detail=f"SKU {sku} not found")

    run = db.execute(
        select(ForecastRun)
        .where(
            ForecastRun.store_id == current_user.store_id,
            ForecastRun.product_id == prod.id,
            ForecastRun.model_name == model,
        )
        .order_by(ForecastRun.trained_at.desc())
        .limit(1)
    ).scalar_one_or_none()

    if run is None:
        raise HTTPException(
            status_code=404,
            detail=f"No {model} forecast run found for SKU {sku} in this store",
        )

    anchor = start_date or date.fromisoformat(settings.DEFAULT_AS_OF_DATE)
    end_d = anchor + timedelta(days=days - 1)

    fc_rows = db.execute(
        select(Forecast)
        .where(
            Forecast.run_id == run.id,
            Forecast.forecast_date >= anchor,
            Forecast.forecast_date <= end_d,
        )
        .order_by(Forecast.forecast_date.asc())
    ).scalars().all()

    if not fc_rows:
        fc_rows = db.execute(
            select(Forecast)
            .where(Forecast.run_id == run.id)
            .order_by(Forecast.forecast_date.asc())
            .limit(days)
        ).scalars().all()

    # Load actuals from sales for any dates in range
    actual_map: dict[date, int] = {}
    if fc_rows:
        min_fc = fc_rows[0].forecast_date
        max_fc = fc_rows[-1].forecast_date
        sales_rows = db.execute(
            select(Sale.sale_date, Sale.quantity_sold).where(
                Sale.store_id == current_user.store_id,
                Sale.product_id == prod.id,
                Sale.sale_date >= min_fc,
                Sale.sale_date <= max_fc,
            )
        ).all()
        actual_map = {r.sale_date: int(r.quantity_sold) for r in sales_rows}

    daily = []
    for f in fc_rows:
        act = actual_map.get(f.forecast_date)
        if act is None and f.actual_qty is not None:
            act = float(f.actual_qty)
        daily.append({
            "ds": f.forecast_date.isoformat(),
            "yhat": round(float(f.predicted_qty), 2),
            "yhat_lower": round(float(f.lower_bound or 0.0), 2),
            "yhat_upper": round(float(f.upper_bound or f.predicted_qty), 2),
            "actual": act,
        })

    predicted_total = round(sum(d["yhat"] for d in daily), 2)
    lower_total = round(sum(d["yhat_lower"] for d in daily), 2)
    upper_total = round(sum(d["yhat_upper"] for d in daily), 2)

    festivals = db.execute(
        select(Festival)
        .where(Festival.start_date >= date(2026, 1, 1), Festival.start_date <= date(2026, 12, 31))
        .order_by(Festival.start_date.asc())
    ).scalars().all()

    return {
        "sku": prod.sku,
        "product": prod.name,
        "category": prod.category,
        "forecast_days": len(daily),
        "predicted_demand": predicted_total,
        "model": run.model_name,
        "model_version": run.model_version,
        "metrics": run.metrics_json,
        "confidence_interval": {
            "lower": lower_total,
            "upper": upper_total,
        },
        "daily": daily,
        "festivals": [
            {
                "name": fv.name,
                "start_date": fv.start_date.isoformat(),
                "end_date": fv.end_date.isoformat(),
            }
            for fv in festivals
        ],
    }
