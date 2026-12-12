"""Unit and integration tests for Inventory Formulas & Reorder Engine (Spec Sections 5 & C)."""
from __future__ import annotations

import math
from datetime import date, timedelta

from app.database import SessionLocal
from app.inventory.reorder_optimizer import (
    apply_moq_pack,
    compute_event_recommendation,
    compute_static_recommendation,
)
from app.inventory.reorder_point import (
    calculate_defestivalized_mean,
    calculate_reorder_point_from_series,
)
from app.inventory.safety_stock import calculate_safety_stock_from_series
from app.models import Festival, Store
from sqlalchemy import select


def test_safety_stock_hand_computed():
    # Series: [10, 12, 14, 16] -> sample std = sqrt(((−3)^2 + (−1)^2 + 1^2 + 3^2)/3) = sqrt(20/3)
    series = [10, 12, 14, 16]
    lead_time = 5
    review = 1
    z = 1.65
    expected_std = math.sqrt(20.0 / 3.0)
    expected = round(z * expected_std * math.sqrt(lead_time + review), 2)
    actual = calculate_safety_stock_from_series(series, lead_time_days=lead_time, review_period_days=review, z=z)
    assert actual == expected


def test_defestivalized_mean_and_rop():
    sales = [20.0, 20.0, 40.0, 40.0]  # mean = 30
    factors = [1.0, 1.0, 2.0, 2.0]    # mean = 1.5 -> d = 30 / 1.5 = 20
    d = calculate_defestivalized_mean(sales, factors)
    assert math.isclose(d, 20.0, rel_tol=1e-6)

    rop = calculate_reorder_point_from_series(sales, lead_time_days=5, review_period_days=1, z=1.65, festival_factors=factors)
    s = calculate_safety_stock_from_series(sales, lead_time_days=5, review_period_days=1, z=1.65)
    assert math.isclose(rop, round(20.0 * 5 + s, 2), rel_tol=1e-5)


def test_apply_moq_pack_rounding():
    assert apply_moq_pack(0.0, moq=12, pack_size=6) == 0
    assert apply_moq_pack(3.0, moq=12, pack_size=6) == 12
    assert apply_moq_pack(13.0, moq=12, pack_size=6) == 18
    assert apply_moq_pack(18.0, moq=12, pack_size=6) == 18


def test_p001_static_and_diwali_recommendations():
    db = SessionLocal()
    try:
        store = db.execute(select(Store).where(Store.name == "Ghaziabad Central")).scalar_one()
        diwali = db.execute(
            select(Festival).where(Festival.name == "Diwali", Festival.start_date >= date(2026, 1, 1))
        ).scalar_one()
        as_of = date(2026, 10, 18)

        static_rec = compute_static_recommendation("P001", store.id, as_of=as_of, db=db)
        fest_rec = compute_event_recommendation("P001", store.id, "diwali", as_of=as_of, db=db)

        assert static_rec.sku == "P001"
        assert fest_rec.sku == "P001"
        assert fest_rec.event == "Diwali"
        assert fest_rec.reorder_qty > 0
        assert fest_rec.reorder_qty > static_rec.reorder_qty
        assert fest_rec.order_by == diwali.start_date - timedelta(days=fest_rec.lead_time_days or 5)
    finally:
        db.close()
