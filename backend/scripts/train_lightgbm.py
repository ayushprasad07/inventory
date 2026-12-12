"""
Train LightGBM demand forecasters for all 60 SKUs, compare per-SKU accuracy
against Prophet, and persist ForecastRun + Forecast rows to Neon.

Usage (from backend/):
    .venv/bin/python -m scripts.train_lightgbm
"""
from __future__ import annotations

import uuid
from pathlib import Path

import pandas as pd
from sqlalchemy import delete, select

from app.database import SessionLocal
from app.forecasting.evaluator import evaluate_forecast
from app.forecasting.lightgbm_model import fit_predict_sku_lgbm
from app.models import Forecast, ForecastRun, Product, Store

PROC_PATH = Path(__file__).resolve().parent.parent / "data" / "processed" / "train.parquet"
MVP_STORE_NAME = "Ghaziabad Central"


def main() -> None:
    df = pd.read_parquet(PROC_PATH)

    db = SessionLocal()
    try:
        store = db.execute(select(Store).where(Store.name == MVP_STORE_NAME)).scalar_one()
        products = db.execute(select(Product)).scalars().all()
        sku_to_prod = {p.sku: p for p in products}

        # Load existing Prophet metrics for comparison
        prophet_runs = db.execute(
            select(ForecastRun).where(
                ForecastRun.store_id == store.id,
                ForecastRun.model_name == "prophet",
            )
        ).scalars().all()
        prophet_wape = {r.product_id: (r.metrics_json or {}).get("wape") for r in prophet_runs}
        prophet_diwali_wape = {r.product_id: (r.metrics_json or {}).get("diwali_wape") for r in prophet_runs}

        # Idempotent cleanup of prior lightgbm v1 runs
        prior_ids = db.execute(
            select(ForecastRun.id).where(
                ForecastRun.store_id == store.id,
                ForecastRun.model_name == "lightgbm",
                ForecastRun.model_version == "v1",
            )
        ).scalars().all()
        if prior_ids:
            db.execute(delete(Forecast).where(Forecast.run_id.in_(prior_ids)))
            db.execute(delete(ForecastRun).where(ForecastRun.id.in_(prior_ids)))
            db.flush()

        rows_summary = []
        forecast_objects: list[Forecast] = []

        for sku in sorted(df["sku"].unique()):
            prod = sku_to_prod[sku]
            sku_df = df[df["sku"] == sku]
            pred_df, eval_df, meta = fit_predict_sku_lgbm(sku_df, future_days_beyond_test=28)
            metrics = evaluate_forecast(eval_df)

            actual_map = dict(zip(pd.to_datetime(eval_df["ds"]).dt.date, eval_df["y"]))

            run_id = uuid.uuid4()
            db.add(
                ForecastRun(
                    id=run_id,
                    store_id=store.id,
                    product_id=prod.id,
                    model_name="lightgbm",
                    model_version="v1",
                    train_window_start=meta["train_window_start"],
                    train_window_end=meta["train_window_end"],
                    params_json=meta["params"],
                    metrics_json=metrics,
                )
            )

            for r in pred_df.itertuples():
                d = pd.Timestamp(r.ds).date()
                actual_val = actual_map.get(d)
                forecast_objects.append(
                    Forecast(
                        id=uuid.uuid4(),
                        run_id=run_id,
                        forecast_date=d,
                        predicted_qty=round(float(r.yhat), 2),
                        lower_bound=round(float(r.yhat_lower), 2),
                        upper_bound=round(float(r.yhat_upper), 2),
                        actual_qty=round(float(actual_val), 2) if actual_val is not None else None,
                    )
                )

            p_wape = prophet_wape.get(prod.id)
            p_dwape = prophet_diwali_wape.get(prod.id)
            winner = (
                "lightgbm"
                if (p_wape is not None and metrics["wape"] < p_wape)
                else "prophet"
            )
            rows_summary.append({
                "sku": sku,
                "name": prod.name,
                "lgbm_wape": metrics["wape"],
                "prophet_wape": p_wape,
                "lgbm_diwali_wape": metrics["diwali_wape"],
                "prophet_diwali_wape": p_dwape,
                "winner": winner,
            })

        db.flush()
        db.add_all(forecast_objects)
        db.commit()

        summary_df = pd.DataFrame(rows_summary)
        print("\nLightGBM vs Prophet Per-SKU Comparison (60 SKUs):")
        print(summary_df.to_string(index=False))
        print("\nWinner counts:")
        print(summary_df["winner"].value_counts().to_string())
        print(
            f"\nLightGBM Mean WAPE: {summary_df['lgbm_wape'].mean():.4f} | "
            f"Mean Diwali WAPE: {summary_df['lgbm_diwali_wape'].mean():.4f}"
        )
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
