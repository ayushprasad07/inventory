"""
LightGBM per-SKU demand forecaster using lag, rolling, calendar, festival,
and promotion features from train.parquet with chronological splitting and
recursive multi-step horizon forecasting.
"""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd

RAW_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "raw"

FEATURE_COLS = [
    "stockout",
    "promotion",
    "selling_price",
    "day_of_week",
    "month",
    "day_of_month",
    "is_weekend",
    "is_month_start",
    "is_month_end",
    "days_to_next_festival",
    "is_festival_window",
    "festival_code",
    "lag_1",
    "lag_7",
    "lag_14",
    "lag_30",
    "roll_mean_7",
    "roll_mean_14",
    "roll_mean_30",
    "roll_std_7",
    "roll_std_14",
    "roll_std_30",
]

FESTIVAL_CODE_MAP = {
    "None": 0,
    "Holi": 1,
    "Eid": 2,
    "RakshaBandhan": 3,
    "Dussehra": 4,
    "Diwali": 5,
}

LGBM_PARAMS = {
    "objective": "regression",
    "n_estimators": 300,
    "learning_rate": 0.04,
    "num_leaves": 31,
    "min_child_samples": 15,
    "subsample": 0.85,
    "colsample_bytree": 0.85,
    "random_state": 42,
    "verbose": -1,
}


def _load_festival_lookup(festivals_path: Path | None = None) -> tuple[np.ndarray, dict[date, str], set[date]]:
    path = festivals_path or (RAW_DIR / "festivals.csv")
    fest = pd.read_csv(path)
    fest["festival_date"] = pd.to_datetime(fest["festival_date"]).dt.date
    fest["start_date"] = pd.to_datetime(fest["start_date"]).dt.date
    fest["end_date"] = pd.to_datetime(fest["end_date"]).dt.date

    fest_dates = np.array(sorted(fest["festival_date"].unique()))
    name_map = dict(zip(fest["festival_date"], fest["name"]))
    window_days: set[date] = set()
    for _, r in fest.iterrows():
        cur = r["start_date"]
        while cur <= r["end_date"]:
            window_days.add(cur)
            cur += timedelta(days=1)
    return fest_dates, name_map, window_days


def fit_predict_sku_lgbm(
    sku_df: pd.DataFrame,
    future_days_beyond_test: int = 28,
    festivals_path: Path | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """
    Fit LightGBM on split=='train' (chronological) and forecast recursively
    across the test window + future_days_beyond_test.
    """
    df = sku_df.sort_values("ds").copy()
    df["ds"] = pd.to_datetime(df["ds"])
    df["stockout"] = df["stockout"].astype(int)
    df["promotion"] = df["promotion"].astype(int)
    df["festival_code"] = df["festival_name"].map(FESTIVAL_CODE_MAP).fillna(0).astype(int)

    train_df = df[df["split"] == "train"].copy()
    test_df = df[df["split"] == "test"].copy()

    X_train = train_df[FEATURE_COLS]
    y_train = train_df["units_sold"].to_numpy(dtype=float)

    model = lgb.LGBMRegressor(**LGBM_PARAMS)
    model.fit(X_train, y_train)

    # Estimate residual scale from training fit (for prediction intervals)
    train_preds = np.clip(model.predict(X_train), 0.0, None)
    resid_std = float(np.std(y_train - train_preds))
    if resid_std < 0.5:
        resid_std = max(0.5, float(np.mean(y_train)) * 0.2)

    fest_dates, name_map, window_days = _load_festival_lookup(festivals_path)

    # Seed history buffer with the last 35 days of train_df actuals
    history = train_df["units_sold"].tail(35).astype(float).tolist()
    base_price = float(train_df["selling_price"].iloc[-1])

    test_by_date = {
        pd.Timestamp(r.ds).date(): r
        for r in test_df.itertuples()
    }

    start_date = test_df["ds"].min().date()
    end_date = test_df["ds"].max().date() + timedelta(days=future_days_beyond_test)

    pred_rows = []
    cur = start_date
    while cur <= end_date:
        ts = pd.Timestamp(cur)
        row_known = test_by_date.get(cur)

        if row_known is not None:
            promo = int(row_known.promotion)
            price = float(row_known.selling_price)
            d2n = int(row_known.days_to_next_festival)
            in_fest = int(row_known.is_festival_window)
            fest_code = int(FESTIVAL_CODE_MAP.get(row_known.festival_name, 0))
        else:
            promo = 0
            price = base_price
            future_fests = [d for d in fest_dates if d >= cur]
            d2n = min((future_fests[0] - cur).days, 60) if future_fests else 60
            in_fest = int(cur in window_days)
            fest_code = int(FESTIVAL_CODE_MAP.get(name_map.get(cur, "None"), 0))

        arr = np.array(history[-30:], dtype=float)
        feat = {
            "stockout": 0,
            "promotion": promo,
            "selling_price": price,
            "day_of_week": ts.day_of_week,
            "month": ts.month,
            "day_of_month": ts.day,
            "is_weekend": int(ts.day_of_week in (5, 6)),
            "is_month_start": int(ts.is_month_start),
            "is_month_end": int(ts.is_month_end),
            "days_to_next_festival": d2n,
            "is_festival_window": in_fest,
            "festival_code": fest_code,
            "lag_1": history[-1],
            "lag_7": history[-7],
            "lag_14": history[-14],
            "lag_30": history[-30],
            "roll_mean_7": float(np.mean(arr[-7:])),
            "roll_mean_14": float(np.mean(arr[-14:])),
            "roll_mean_30": float(np.mean(arr[-30:])),
            "roll_std_7": float(np.std(arr[-7:], ddof=1)),
            "roll_std_14": float(np.std(arr[-14:], ddof=1)),
            "roll_std_30": float(np.std(arr[-30:], ddof=1)),
        }
        X_step = pd.DataFrame([feat], columns=FEATURE_COLS)
        yhat = float(max(0.0, model.predict(X_step)[0]))
        half_width = 1.645 * resid_std
        yhat_lower = max(0.0, yhat - half_width)
        yhat_upper = yhat + half_width

        pred_rows.append({
            "ds": ts,
            "yhat": yhat,
            "yhat_lower": yhat_lower,
            "yhat_upper": yhat_upper,
        })
        history.append(yhat)
        cur += timedelta(days=1)

    pred_df = pd.DataFrame(pred_rows)
    test_eval_df = test_df[["ds", "units_sold"]].rename(columns={"units_sold": "y"}).merge(
        pred_df, on="ds", how="inner"
    )
    meta = {
        "train_window_start": train_df["ds"].min().date(),
        "train_window_end": train_df["ds"].max().date(),
        "params": LGBM_PARAMS,
    }
    return pred_df, test_eval_df, meta
