"""
Train Prophet demand forecasters for all 60 SKUs of the MVP store and persist
ForecastRun + Forecast rows to Neon.

Usage (from backend/):
    .venv/bin/python -m scripts.train_prophet
"""
from __future__ import annotations

import uuid
from pathlib import Path

import pandas as pd
from sqlalchemy import delete, select

from app.database import SessionLocal
from app.forecasting.evaluator import evaluate_forecast
from app.forecasting.prophet_model import build_holidays_df, fit_predict_sku
from app.models import Forecast, ForecastRun, Product, Store

PROC_PATH = Path(__file__).resolve().parent.parent / "data" / "processed" / "train.parquet"
MVP_STORE_NAME = "Ghaziabad Central"


def main() -> None:
    df = pd.read_parquet(PROC_PATH)
    holidays_df = build_holidays_df()

    db = SessionLocal()
    try:
        store = db.execute(select(Store).where(Store.name == MVP_STORE_NAME)).scalar_one()
        products = db.execute(select(Product)).scalars().all()
        sku_to_prod = {p.sku: p for p in products}

        # Idempotent cleanup of prior prophet v1 runs for this store
        prior_ids = db.execute(
            select(ForecastRun.id).where(
                ForecastRun.store_id == store.id,
                ForecastRun.model_name == "prophet",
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
            pred_df, eval_df, meta = fit_predict_sku(sku_df, holidays_df, future_days_beyond_test=28)
            metrics = evaluate_forecast(eval_df)

            actual_map = dict(zip(pd.to_datetime(eval_df["ds"]).dt.date, eval_df["y"]))

            run_id = uuid.uuid4()
            run = ForecastRun(
                id=run_id,
                store_id=store.id,
                product_id=prod.id,
                model_name="prophet",
                model_version="v1",
                train_window_start=meta["train_window_start"],
                train_window_end=meta["train_window_end"],
                params_json=meta["params"],
                metrics_json=metrics,
            )
            db.add(run)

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

            sep_mean = eval_df[pd.to_datetime(eval_df["ds"]).dt.month == 9]["yhat"].mean()
            diwali_mean = eval_df[
                (pd.to_datetime(eval_df["ds"]).dt.date >= pd.Timestamp("2026-11-01").date())
                & (pd.to_datetime(eval_df["ds"]).dt.date <= pd.Timestamp("2026-11-11").date())
            ]["yhat"].mean()

            rows_summary.append({
                "sku": sku,
                "name": prod.name,
                "mae": metrics["mae"],
                "rmse": metrics["rmse"],
                "wape": metrics["wape"],
                "mape": metrics["mape"],
                "diwali_wape": metrics["diwali_wape"],
                "sep_yhat": round(float(sep_mean), 2),
                "diwali_yhat": round(float(diwali_mean), 2),
            })

        db.flush()
        db.add_all(forecast_objects)
        db.commit()

        summary_df = pd.DataFrame(rows_summary)
        print("\nProphet Per-SKU Evaluation Summary (60 SKUs):")
        print(summary_df.to_string(index=False))
        print(f"\nMean WAPE: {summary_df['wape'].mean():.4f} | Mean Diwali WAPE: {summary_df['diwali_wape'].mean():.4f}")
        print(f"Saved {len(rows_summary)} ForecastRun rows and {len(forecast_objects)} Forecast rows.")
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
