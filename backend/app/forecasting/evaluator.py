"""
Forecast accuracy evaluator.

Computes MAE, RMSE, WAPE, and MAPE over the full test window and separately
for Diwali week (2026-11-01 .. 2026-11-11). Guards against divide-by-zero
so no SKU ever emits NaN metrics.
"""
from __future__ import annotations

from datetime import date
import numpy as np
import pandas as pd

DIWALI_WEEK_START = date(2026, 11, 1)
DIWALI_WEEK_END = date(2026, 11, 11)


def _safe_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict[str, float]:
    y_true = np.asarray(y_true, dtype=float)
    y_pred = np.asarray(y_pred, dtype=float)
    if len(y_true) == 0:
        return {"mae": 0.0, "rmse": 0.0, "wape": 0.0, "mape": 0.0}

    err = np.abs(y_true - y_pred)
    mae = float(np.mean(err))
    rmse = float(np.sqrt(np.mean((y_true - y_pred) ** 2)))

    total_actual = float(np.sum(np.abs(y_true)))
    wape = float(np.sum(err) / total_actual) if total_actual > 1e-9 else 0.0

    nz = y_true > 0
    if np.any(nz):
        mape = float(np.mean(err[nz] / y_true[nz]))
    else:
        mape = 0.0

    return {
        "mae": round(mae, 4),
        "rmse": round(rmse, 4),
        "wape": round(wape, 4),
        "mape": round(mape, 4),
    }


def evaluate_forecast(
    df: pd.DataFrame,
    date_col: str = "ds",
    actual_col: str = "y",
    pred_col: str = "yhat",
    diwali_start: date = DIWALI_WEEK_START,
    diwali_end: date = DIWALI_WEEK_END,
) -> dict[str, float]:
    """Evaluate predictions against actuals for full window and Diwali week."""
    dates = pd.to_datetime(df[date_col]).dt.date
    overall = _safe_metrics(df[actual_col].to_numpy(), df[pred_col].to_numpy())

    mask_diwali = (dates >= diwali_start) & (dates <= diwali_end)
    diwali_df = df[mask_diwali]
    diwali = _safe_metrics(
        diwali_df[actual_col].to_numpy(),
        diwali_df[pred_col].to_numpy(),
    )

    return {
        **overall,
        "diwali_mae": diwali["mae"],
        "diwali_rmse": diwali["rmse"],
        "diwali_wape": diwali["wape"],
        "diwali_mape": diwali["mape"],
        "n_test_days": int(len(df)),
        "n_diwali_days": int(len(diwali_df)),
    }
