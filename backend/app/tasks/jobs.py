"""Scheduled Celery background jobs (Spec Step I2). Each job writes an AgentLog row."""
from __future__ import annotations

import uuid
from datetime import date, timedelta

import pandas as pd
from sqlalchemy import func, select

from app.config import settings
from app.database import SessionLocal
from app.forecasting.evaluator import evaluate_forecast
from app.inventory.reorder_optimizer import compute_static_recommendation
from app.inventory.reorder_point import compute_avg_daily_demand_and_safety
from app.models import AgentLog, Forecast, ForecastRun, Inventory, Product, Sale, Store
from app.tasks.celery_app import celery_app


def _log_job(db, store_id: uuid.UUID, tool_name: str, summary: str) -> None:
    db.add(
        AgentLog(
            id=uuid.uuid4(),
            trace_id=f"celery-{uuid.uuid4()}",
            store_id=store_id,
            agent="scheduler",
            tool=tool_name,
            args_json={"scheduled": True},
            result_summary=summary,
            latency_ms=0,
        )
    )


@celery_app.task(name="app.tasks.jobs.nightly_inventory_sync")
def nightly_inventory_sync() -> dict:
    as_of = date.fromisoformat(settings.DEFAULT_AS_OF_DATE)
    db = SessionLocal()
    try:
        store = db.execute(select(Store).where(Store.name == "Ghaziabad Central")).scalar_one()
        inv_rows = db.execute(
            select(Inventory, Product)
            .join(Product, Product.id == Inventory.product_id)
            .where(Inventory.store_id == store.id)
        ).all()
        updated = 0
        for inv, prod in inv_rows:
            d, s, lead_time, _ = compute_avg_daily_demand_and_safety(db, store.id, prod, as_of)
            inv.safety_stock = int(round(s))
            inv.reorder_point = int(round(d * lead_time + s))
            updated += 1
        _log_job(db, store.id, "nightly_inventory_sync", f"Recomputed ROP & safety stock for {updated} SKUs")
        db.commit()
        return {"updated": updated}
    finally:
        db.close()


@celery_app.task(name="app.tasks.jobs.generate_daily_forecasts")
def generate_daily_forecasts() -> dict:
    db = SessionLocal()
    try:
        store = db.execute(select(Store).where(Store.name == "Ghaziabad Central")).scalar_one()
        run_count = db.execute(
            select(func.count(ForecastRun.id)).where(ForecastRun.store_id == store.id)
        ).scalar() or 0
        _log_job(db, store.id, "generate_daily_forecasts", f"Verified {run_count} active forecast runs")
        db.commit()
        return {"forecast_runs": int(run_count)}
    finally:
        db.close()


@celery_app.task(name="app.tasks.jobs.check_low_stock")
def check_low_stock() -> dict:
    as_of = date.fromisoformat(settings.DEFAULT_AS_OF_DATE)
    db = SessionLocal()
    try:
        store = db.execute(select(Store).where(Store.name == "Ghaziabad Central")).scalar_one()
        products = db.execute(select(Product)).scalars().all()
        triggered = []
        for prod in products:
            rec = compute_static_recommendation(prod.sku, store.id, as_of=as_of, db=db)
            if rec.reorder_qty > 0:
                triggered.append(prod.sku)
        _log_job(db, store.id, "check_low_stock", f"{len(triggered)} SKUs at or below ROP")
        db.commit()
        return {"low_stock_count": len(triggered), "skus": triggered[:10]}
    finally:
        db.close()


@celery_app.task(name="app.tasks.jobs.evaluate_forecast_accuracy")
def evaluate_forecast_accuracy() -> dict:
    db = SessionLocal()
    try:
        store = db.execute(select(Store).where(Store.name == "Ghaziabad Central")).scalar_one()
        runs = db.execute(
            select(ForecastRun).where(
                ForecastRun.store_id == store.id,
                ForecastRun.model_name == "prophet",
            )
        ).scalars().all()
        evaluated = 0
        for run in runs:
            fc = db.execute(
                select(Forecast.forecast_date, Forecast.predicted_qty, Forecast.actual_qty)
                .where(Forecast.run_id == run.id, Forecast.actual_qty.is_not(None))
            ).all()
            if fc:
                df = pd.DataFrame(fc, columns=["ds", "yhat", "y"])
                run.metrics_json = evaluate_forecast(df)
                evaluated += 1
        _log_job(db, store.id, "evaluate_forecast_accuracy", f"Evaluated {evaluated} Prophet runs")
        db.commit()
        return {"evaluated": evaluated}
    finally:
        db.close()


@celery_app.task(name="app.tasks.jobs.retrain_check")
def retrain_check() -> dict:
    db = SessionLocal()
    try:
        store = db.execute(select(Store).where(Store.name == "Ghaziabad Central")).scalar_one()
        latest_sale = db.execute(
            select(func.max(Sale.sale_date)).where(Sale.store_id == store.id)
        ).scalar()
        latest_train = db.execute(
            select(func.max(ForecastRun.train_window_end)).where(ForecastRun.store_id == store.id)
        ).scalar()
        new_days = (latest_sale - latest_train).days if (latest_sale and latest_train) else 0
        should_retrain = new_days >= 30
        _log_job(
            db,
            store.id,
            "retrain_check",
            f"new_days={new_days}, should_retrain={should_retrain}",
        )
        db.commit()
        return {"new_days": new_days, "should_retrain": should_retrain}
    finally:
        db.close()
