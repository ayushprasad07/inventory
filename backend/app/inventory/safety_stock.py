"""
Safety stock calculation (Spec Section 5.2).

Formula:
    S = Z * sigma_d * sqrt(L + R)

Where:
  - Z: service-level factor (1.65 for 95%, 1.28 for 90%). Default 1.65.
  - sigma_d: std of daily demand over trailing 28..90 days from units_sold
    EXCLUDING stockout days (stockout == False).
  - L: supplier lead_time_days.
  - R: review period in days (default 1 for nightly job).
"""
from __future__ import annotations

import math
import uuid
from datetime import date, timedelta
from typing import Sequence

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import Product, Sale, Supplier


def calculate_safety_stock_from_series(
    sales_non_stockout: Sequence[float],
    lead_time_days: int,
    review_period_days: int = 1,
    z: float = 1.65,
) -> float:
    """Pure formula implementation for S = Z * sigma_d * sqrt(L + R)."""
    arr = np.asarray(list(sales_non_stockout), dtype=float)
    if len(arr) < 2:
        sigma_d = float(arr[0]) * 0.5 if len(arr) == 1 else 0.0
    else:
        sigma_d = float(np.std(arr, ddof=1))
    horizon = max(1, int(lead_time_days) + int(review_period_days))
    return round(float(z * sigma_d * math.sqrt(horizon)), 2)


def get_trailing_non_stockout_sales(
    db: Session,
    store_id: uuid.UUID,
    product_id: uuid.UUID,
    as_of: date,
    window_days: int = 60,
) -> list[tuple[date, int]]:
    """Return (sale_date, quantity_sold) for trailing [as_of - window_days + 1, as_of] excluding stockout=True."""
    window = max(28, min(90, int(window_days)))
    start_d = as_of - timedelta(days=window - 1)
    rows = db.execute(
        select(Sale.sale_date, Sale.quantity_sold)
        .where(
            Sale.store_id == store_id,
            Sale.product_id == product_id,
            Sale.sale_date >= start_d,
            Sale.sale_date <= as_of,
            Sale.stockout.is_(False),
        )
        .order_by(Sale.sale_date.asc())
    ).all()
    return [(r.sale_date, int(r.quantity_sold)) for r in rows]


def compute_safety_stock(
    sku: str,
    store_id: uuid.UUID | str,
    as_of: date,
    Z: float = 1.65,
    db: Session | None = None,
    window_days: int = 60,
    review_period_days: int = 1,
) -> float:
    """Compute safety stock S for a SKU at a store as of `as_of`."""
    sid = uuid.UUID(str(store_id))
    owns_db = db is None
    sess = db or SessionLocal()
    try:
        prod = sess.execute(select(Product).where(Product.sku == sku)).scalar_one()
        lead_time = 5
        if prod.supplier_id:
            sup = sess.execute(select(Supplier).where(Supplier.id == prod.supplier_id)).scalar_one_or_none()
            if sup is not None:
                lead_time = int(sup.lead_time_days)

        series = get_trailing_non_stockout_sales(sess, sid, prod.id, as_of, window_days=window_days)
        sales_vals = [q for _, q in series]
        return calculate_safety_stock_from_series(
            sales_vals,
            lead_time_days=lead_time,
            review_period_days=review_period_days,
            z=Z,
        )
    finally:
        if owns_db:
            sess.close()
