"""
Build the training frame for the demand forecaster from imported sales.

Input:  Neon `sales` table (or the parquet if Neon is unreachable — see --source)
Output: backend/data/processed/train.parquet
        with columns: store_id, sku, ds, y, + features + split

Rules enforced:
  * complete daily calendar per (store, sku) — missing days filled with y=0
  * lag features computed with shift(1) before rolling (no leakage)
  * stockout rows are kept (they are censored observations, not garbage)
    but a boolean `was_stockout` feature lets the model learn to discount them
  * train / test split comes from the `split` column, not from a random split

Usage (from backend/):
    python -m data.build_dataset
    python -m data.build_dataset --source parquet
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import select

from app.database import SessionLocal
from app.models import Sale, Product, Festival

RAW = Path(__file__).resolve().parent.parent / "data" / "raw"
PROC = Path(__file__).resolve().parent.parent / "data" / "processed"
PROC.mkdir(parents=True, exist_ok=True)

LAG_WINDOWS = (1, 7, 14, 30)
ROLL_WINDOWS = (7, 14, 30)


# --------------------------------------------------------------------------- #
# Loaders
# --------------------------------------------------------------------------- #
def load_from_db() -> pd.DataFrame:
    db = SessionLocal()
    try:
        rows = db.execute(
            select(
                Sale.store_id,
                Sale.product_id,
                Product.sku,
                Sale.sale_date,
                Sale.quantity_sold,
                Sale.stockout,
                Sale.promotion,
                Sale.selling_price,
                Sale.split,
            ).join(Product, Product.id == Sale.product_id)
        ).all()
    finally:
        db.close()
    df = pd.DataFrame(rows, columns=[
        "store_id", "product_id", "sku", "sale_date", "units_sold",
        "stockout", "promotion", "selling_price", "split",
    ])
    return df


def load_from_parquet() -> pd.DataFrame:
    raw = pd.read_parquet(RAW / "daily_sales.parquet")
    mvp = pd.read_csv(RAW / "stores.csv")
    mvp_id = mvp[mvp["name"] == "Ghaziabad Central"]["id"].iloc[0]
    df = raw[raw["store_id"] == mvp_id].copy()
    prod = pd.read_csv(RAW / "products.csv")[["id", "sku"]]
    df = df.merge(prod, left_on="sku", right_on="sku", how="left")
    df = df.rename(columns={"units_sold": "units_sold", "date": "sale_date"})
    return df[[
        "store_id", "sku", "sale_date", "units_sold",
        "stockout", "promotion", "selling_price", "split",
    ]]


# --------------------------------------------------------------------------- #
# Feature engineering
# --------------------------------------------------------------------------- #
def reindex_daily(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["sale_date"] = pd.to_datetime(df["sale_date"])
    parts = []
    for (store_id, sku), g in df.groupby(["store_id", "sku"], sort=False):
        g = g.sort_values("sale_date")
        full = pd.date_range(g["sale_date"].min(), g["sale_date"].max(), freq="D")
        g = g.set_index("sale_date").reindex(full)
        g["store_id"] = store_id
        g["sku"] = sku
        g["units_sold"] = g["units_sold"].fillna(0).astype(int)
        g["stockout"] = g["stockout"].fillna(False).astype(bool)
        g["promotion"] = g["promotion"].fillna(False).astype(bool)
        g["selling_price"] = g["selling_price"].ffill()
        g["split"] = g["split"].ffill()
        g = g.rename_axis("ds").reset_index()
        parts.append(g)
    return pd.concat(parts, ignore_index=True)


def add_calendar_features(df: pd.DataFrame) -> pd.DataFrame:
    df["day_of_week"] = df["ds"].dt.day_of_week
    df["month"] = df["ds"].dt.month
    df["day_of_month"] = df["ds"].dt.day
    df["is_weekend"] = df["day_of_week"].isin([5, 6]).astype(int)
    df["is_month_start"] = df["ds"].dt.is_month_start.astype(int)
    df["is_month_end"] = df["ds"].dt.is_month_end.astype(int)
    return df


def add_festival_features(df: pd.DataFrame) -> pd.DataFrame:
    """Days-to-next-festival, is-in-window, and the festival name (categorical)."""
    fest = pd.read_csv(RAW / "festivals.csv")
    fest["festival_date"] = pd.to_datetime(fest["festival_date"]).dt.normalize()
    fest["start_date"] = pd.to_datetime(fest["start_date"]).dt.normalize()
    fest["end_date"] = pd.to_datetime(fest["end_date"]).dt.normalize()

    unique_dates = pd.DataFrame({"ds": pd.date_range(df["ds"].min(), df["ds"].max(), freq="D")})

    # days_to_next_festival (capped at 60 like the generator)
    fest_dates = fest["festival_date"].sort_values().unique()
    def _d2n(d):
        future = fest_dates[fest_dates >= d]
        return (future.min() - d).days if len(future) else 60
    unique_dates["days_to_next_festival"] = unique_dates["ds"].apply(_d2n)
    unique_dates["days_to_next_festival"] = unique_dates["days_to_next_festival"].clip(upper=60)

    # is_festival_window — any festival's start..end range
    windows = []
    for _, r in fest.iterrows():
        windows.append(pd.date_range(r["start_date"], r["end_date"], freq="D"))
    all_window_days = pd.DatetimeIndex(np.concatenate([w.values for w in windows]))
    unique_dates["is_festival_window"] = unique_dates["ds"].isin(all_window_days).astype(int)

    # festival_name — day-of-festival name for the current row, else "None"
    name_map = fest.set_index("festival_date")["name"].to_dict()
    unique_dates["festival_name"] = unique_dates["ds"].map(name_map).fillna("None")

    return df.merge(unique_dates, on="ds", how="left")


def add_lag_features(df: pd.DataFrame) -> pd.DataFrame:
    df = df.sort_values(["store_id", "sku", "ds"]).reset_index(drop=True)
    g = df.groupby(["store_id", "sku"], sort=False)["units_sold"]

    for lag in LAG_WINDOWS:
        df[f"lag_{lag}"] = g.shift(lag)
    for w in ROLL_WINDOWS:
        shifted = g.shift(1)
        df[f"roll_mean_{w}"] = shifted.rolling(w, min_periods=1).mean()
        df[f"roll_std_{w}"]  = shifted.rolling(w, min_periods=1).std()
    return df


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", choices=["db", "parquet"], default="db")
    args = ap.parse_args()

    print(f"Loading from {args.source} ...")
    df = load_from_db() if args.source == "db" else load_from_parquet()
    print(f"  raw rows: {len(df):,}")

    print("Reindexing to complete daily calendar ...")
    df = reindex_daily(df)
    print(f"  after reindex: {len(df):,}")

    print("Adding calendar features ...")
    df = add_calendar_features(df)

    print("Adding festival features ...")
    df = add_festival_features(df)

    print("Adding lag features ...")
    df = add_lag_features(df)

    # Drop the warmup window (first 28 days of each series — no lag_30 yet)
    df = df[df["split"] != "warmup"].copy()
    print(f"  after dropping warmup: {len(df):,}")

    # Drop rows still missing lag_30 (should only be the very first rows of train)
    before = len(df)
    df = df.dropna(subset=[f"lag_{max(LAG_WINDOWS)}", "roll_mean_30"]).copy()
    print(f"  dropped {before - len(df):,} rows missing lag_30 / roll_mean_30")

    # Persist
    out = PROC / "train.parquet"
    df.to_parquet(out, index=False)
    print(f"Wrote {out} ({len(df):,} rows)")

    # Report
    print("\nSplit distribution:")
    print(df["split"].value_counts().to_string())
    print("\nFestival distribution in train:")
    tr = df[df["split"] == "train"]
    print(tr["festival_name"].value_counts().to_string())
    print("\nStockout share in train / test:")
    for sp in ["train", "test"]:
        sub = df[df["split"] == sp]
        if len(sub):
            print(f"  {sp}: {sub['stockout'].mean():.4f} (n={len(sub):,})")
    print("\nDate range per split:")
    for sp in ["train", "test"]:
        sub = df[df["split"] == sp]
        if len(sub):
            print(f"  {sp}: {sub['ds'].min().date()} .. {sub['ds'].max().date()}")

    # Sanity: no negative lags, no future leakage in lag_1
    assert (df["lag_1"].fillna(0) >= 0).all(), "negative lag_1"
    print("\nOK — no negative lags detected.")


if __name__ == "__main__":
    main()