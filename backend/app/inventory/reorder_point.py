"""
Reorder point calculation (Spec Section 5.3).

Formula:
    ROP = d * L + S

Where:
  - d = average daily demand (trailing, excluding stockout days), computed as
    mean(units_sold) / mean(festival_factor) if a festival falls in the window
    (de-festivalization).
  - L = supplier lead_time_days.
  - S = safety stock from safety_stock.py.
"""
from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Sequence

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.inventory.safety_stock import (
    calculate_safety_stock_from_series,
    get_trailing_non_stockout_sales,
)
from app.models import Festival, Product, Supplier

# Category-level peak festival multipliers from generator_assumptions.json
# used for de-festivalizing trailing windows that overlap a festival.
CATEGORY_FESTIVAL_PEAK = {
    "Dry Fruits": {"Diwali": 3.0, "Holi": 1.2, "Dussehra": 1.3, "RakshaBandhan": 1.8, "Eid": 1.6},
    "Sweets": {"Diwali": 2.8, "Holi": 2.0, "Dussehra": 1.5, "RakshaBandhan": 2.5, "Eid": 1.8},
    "Dairy": {"Diwali": 1.6, "Holi": 1.5, "Dussehra": 1.2, "RakshaBandhan": 1.4, "Eid": 1.5},
    "FestivalDecor": {"Diwali": 4.0, "Holi": 1.1, "Dussehra": 1.8, "RakshaBandhan": 1.2, "Eid": 1.1},
    "Staples": {"Diwali": 1.25, "Holi": 1.1, "Dussehra": 1.1, "RakshaBandhan": 1.05, "Eid": 1.2},
    "Snacks": {"Diwali": 2.0, "Holi": 2.0, "Dussehra": 1.3, "RakshaBandhan": 1.4, "Eid": 1.4},
    "Beverages": {"Diwali": 1.6, "Holi": 1.9, "Dussehra": 1.2, "RakshaBandhan": 1.2, "Eid": 1.3},
}


def calculate_defestivalized_mean(
    sales_non_stockout: Sequence[float],
    festival_factors: Sequence[float] | None = None,
) -> float:
    """Compute d = mean(units_sold) / mean(festival_factor)."""
    arr = np.asarray(list(sales_non_stockout), dtype=float)
    if len(arr) == 0:
        return 0.0
    mean_sales = float(np.mean(arr))
    if festival_factors is None or len(festival_factors) == 0:
        return mean_sales
    mean_factor = float(np.mean(np.asarray(list(festival_factors), dtype=float)))
    mean_factor = max(1.0, mean_factor)
    return mean_sales / mean_factor


def calculate_reorder_point_from_series(
    sales_non_stockout: Sequence[float],
    lead_time_days: int,
    review_period_days: int = 1,
    z: float = 1.65,
    festival_factors: Sequence[float] | None = None,
) -> float:
    """Pure formula implementation for ROP = d * L + S."""
    d = calculate_defestivalized_mean(sales_non_stockout, festival_factors)
    s = calculate_safety_stock_from_series(
        sales_non_stockout,
        lead_time_days=lead_time_days,
        review_period_days=review_period_days,
        z=z,
    )
    return round(float(d * int(lead_time_days) + s), 2)


def _festival_factors_for_dates(
    db: Session,
    dates: Sequence[date],
    category: str | None,
) -> list[float]:
    if not dates:
        return []
    min_d, max_d = min(dates), max(dates)
    fests = db.execute(
        select(Festival).where(
            Festival.end_date >= min_d,
            Festival.start_date <= max_d,
        )
    ).scalars().all()
    if not fests:
        return [1.0] * len(dates)

    cat_map = CATEGORY_FESTIVAL_PEAK.get(category or "", {})
    factors: list[float] = []
    for d in dates:
        f_val = 1.0
        for ev in fests:
            if ev.start_date <= d <= ev.end_date:
                peak = cat_map.get(ev.name, 1.5)
                # Average ramp uplift over window is roughly half the peak excess
                mid_factor = 1.0 + 0.5 * (peak - 1.0)
                f_val = max(f_val, mid_factor)
        factors.append(f_val)
    return factors


def compute_avg_daily_demand_and_safety(
    db: Session,
    store_id: uuid.UUID,
    product: Product,
    as_of: date,
    z: float = 1.65,
    window_days: int = 60,
    review_period_days: int = 1,
) -> tuple[float, float, int, list[tuple[date, int]]]:
    """Return (d, S, lead_time_days, non_stockout_series)."""
    lead_time = 5
    if product.supplier_id:
        sup = db.execute(select(Supplier).where(Supplier.id == product.supplier_id)).scalar_one_or_none()
        if sup is not None:
            lead_time = int(sup.lead_time_days)

    series = get_trailing_non_stockout_sales(db, store_id, product.id, as_of, window_days=window_days)
    dates = [d for d, _ in series]
    sales_vals = [q for _, q in series]
    factors = _festival_factors_for_dates(db, dates, product.category)

    d = calculate_defestivalized_mean(sales_vals, factors)
    s = calculate_safety_stock_from_series(
        sales_vals,
        lead_time_days=lead_time,
        review_period_days=review_period_days,
        z=z,
    )
    return d, s, lead_time, series


def compute_reorder_point(
    sku: str,
    store_id: uuid.UUID | str,
    as_of: date,
    Z: float = 1.65,
    db: Session | None = None,
    window_days: int = 60,
    review_period_days: int = 1,
) -> float:
    """Compute ROP = d * L + S for a SKU at a store as of `as_of`."""
    sid = uuid.UUID(str(store_id))
    owns_db = db is None
    sess = db or SessionLocal()
    try:
        prod = sess.execute(select(Product).where(Product.sku == sku)).scalar_one()
        d, s, lead_time, _ = compute_avg_daily_demand_and_safety(
            sess, sid, prod, as_of, z=Z, window_days=window_days, review_period_days=review_period_days
        )
        return round(float(d * lead_time + s), 2)
    finally:
        if owns_db:
            sess.close()
