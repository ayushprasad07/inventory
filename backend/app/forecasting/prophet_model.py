"""
Prophet per-SKU demand forecaster with Indian festival windows and promotion regressors.
"""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import pandas as pd
from prophet import Prophet

# Silence verbose cmdstanpy / prophet logs during 60-SKU loop
logging.getLogger("cmdstanpy").setLevel(logging.WARNING)
logging.getLogger("prophet").setLevel(logging.WARNING)

RAW_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "raw"

PROPHET_PARAMS = {
    "weekly_seasonality": True,
    "yearly_seasonality": True,
    "daily_seasonality": False,
    "changepoint_prior_scale": 0.05,
    "seasonality_mode": "multiplicative",
}


def build_holidays_df(festivals_path: Path | None = None) -> pd.DataFrame:
    """Build Prophet custom holidays DataFrame from festivals.csv."""
    path = festivals_path or (RAW_DIR / "festivals.csv")
    fest = pd.read_csv(path)
    fest["festival_date"] = pd.to_datetime(fest["festival_date"])
    fest["start_date"] = pd.to_datetime(fest["start_date"])
    fest["end_date"] = pd.to_datetime(fest["end_date"])

    return pd.DataFrame({
        "holiday": fest["name"],
        "ds": fest["festival_date"],
        "lower_window": (fest["start_date"] - fest["festival_date"]).dt.days.astype(int),
        "upper_window": (fest["end_date"] - fest["festival_date"]).dt.days.astype(int),
    })


def fit_predict_sku(
    sku_df: pd.DataFrame,
    holidays_df: pd.DataFrame,
    future_days_beyond_test: int = 28,
) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """
    Fit Prophet on split=='train' for one SKU, predict over test + future_days_beyond_test.

    Returns:
      - forecast_df: columns [ds, yhat, yhat_lower, yhat_upper] covering test + 28d
      - test_eval_df: columns [ds, y, yhat, yhat_lower, yhat_upper] on split=='test'
      - meta: dict with train_window_start, train_window_end, params
    """
    df = sku_df.sort_values("ds").copy()
    df["ds"] = pd.to_datetime(df["ds"])
    df["promotion"] = df["promotion"].astype(int)
    df["is_festival_window"] = df["is_festival_window"].astype(int)

    train_df = df[df["split"] == "train"][["ds", "y" if "y" in df.columns else "units_sold", "promotion", "is_festival_window"]].rename(
        columns={"units_sold": "y"}
    )
    test_df = df[df["split"] == "test"][["ds", "y" if "y" in df.columns else "units_sold", "promotion", "is_festival_window"]].rename(
        columns={"units_sold": "y"}
    )

    m = Prophet(
        holidays=holidays_df,
        weekly_seasonality=PROPHET_PARAMS["weekly_seasonality"],
        yearly_seasonality=PROPHET_PARAMS["yearly_seasonality"],
        daily_seasonality=PROPHET_PARAMS["daily_seasonality"],
        changepoint_prior_scale=PROPHET_PARAMS["changepoint_prior_scale"],
        seasonality_mode=PROPHET_PARAMS["seasonality_mode"],
    )
    m.add_regressor("promotion")
    m.add_regressor("is_festival_window")
    m.fit(train_df)

    # Future frame covers test window + 28 days beyond test_df max date
    last_test_date = test_df["ds"].max()
    extra_dates = pd.date_range(
        last_test_date + pd.Timedelta(days=1),
        periods=future_days_beyond_test,
        freq="D",
    )

    # Check if any extra dates fall inside a festival window
    fest_windows = []
    for _, row in holidays_df.iterrows():
        s = row["ds"] + pd.Timedelta(days=int(row["lower_window"]))
        e = row["ds"] + pd.Timedelta(days=int(row["upper_window"]))
        fest_windows.append((s, e))

    def _in_fest(d: pd.Timestamp) -> int:
        return int(any(s <= d <= e for s, e in fest_windows))

    extra_df = pd.DataFrame({
        "ds": extra_dates,
        "promotion": 0,
        "is_festival_window": [_in_fest(d) for d in extra_dates],
    })

    future = pd.concat(
        [test_df[["ds", "promotion", "is_festival_window"]], extra_df],
        ignore_index=True,
    )

    pred = m.predict(future)[["ds", "yhat", "yhat_lower", "yhat_upper"]].copy()
    for col in ("yhat", "yhat_lower", "yhat_upper"):
        pred[col] = np.clip(pred[col].to_numpy(), 0.0, None)

    test_eval_df = test_df[["ds", "y"]].merge(pred, on="ds", how="inner")

    meta = {
        "train_window_start": train_df["ds"].min().date(),
        "train_window_end": train_df["ds"].max().date(),
        "params": PROPHET_PARAMS,
    }
    return pred, test_eval_df, meta
