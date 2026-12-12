"""
Static and festive reorder optimizer (Spec Sections 5.3, 5.4, 5.5).

Formulas:
  InventoryPosition = OnHand + OnOrder - Reserved
  Static:
    ROP    = d * L + S
    Target = d * (L + R) + S
    Trigger if InventoryPosition <= ROP
  Festive:
    h           = (event_end - today).days
    D_h         = sum(forecast_daily[t] for t in today .. event_end)
    S_fest      = Z * sigma_fest * sqrt(h)
    Target_fest = D_h + S_fest
    order_by    = event_start - L
  Combined:
    Target_final = max(Target_static, Target_fest)
    Q_raw        = max(0, Target_final - InventoryPosition)
    Q            = max(MOQ, ceil(Q_raw / PackSize) * PackSize) if Q_raw > 0 else 0
"""
from __future__ import annotations

from collections import defaultdict
import math
import uuid
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal
from app.inventory.reorder_point import (
    CATEGORY_FESTIVAL_PEAK,
    calculate_defestivalized_mean,
    compute_avg_daily_demand_and_safety,
)
from app.inventory.safety_stock import calculate_safety_stock_from_series
from app.models import (
    Festival,
    Forecast,
    ForecastRun,
    Inventory,
    InventorySnapshot,
    Product,
    PurchaseOrder,
    PurchaseOrderItem,
    Sale,
    Supplier,
)

POST_FESTIVAL_NO_RESTOCK_DAYS = 14


def get_default_as_of() -> date:
    return date.fromisoformat(settings.DEFAULT_AS_OF_DATE)


@dataclass
class Recommendation:
    sku: str
    forecast_demand: float
    current_stock: int
    on_order: int
    reserved: int
    safety_stock: float
    reorder_point: float
    reorder_qty: int
    priority: str  # "high" | "medium" | "low"
    reason: str
    event: str | None = None
    order_by: date | None = None
    product_name: str | None = None
    category: str | None = None
    supplier_name: str | None = None
    lead_time_days: int | None = None
    unit_cost: float | None = None
    post_festival_no_restock_days: int = 0

    def to_dict(self) -> dict:
        return {
            "sku": self.sku,
            "product_name": self.product_name,
            "category": self.category,
            "supplier_name": self.supplier_name,
            "lead_time_days": self.lead_time_days,
            "unit_cost": self.unit_cost,
            "forecast_demand": round(float(self.forecast_demand), 2),
            "current_stock": int(self.current_stock),
            "on_order": int(self.on_order),
            "reserved": int(self.reserved),
            "inventory_position": int(self.current_stock + self.on_order - self.reserved),
            "safety_stock": round(float(self.safety_stock), 2),
            "reorder_point": round(float(self.reorder_point), 2),
            "reorder_qty": int(self.reorder_qty),
            "priority": self.priority,
            "reason": self.reason,
            "event": self.event,
            "order_by": self.order_by.isoformat() if self.order_by else None,
            "post_festival_no_restock_days": int(self.post_festival_no_restock_days),
        }


def apply_moq_pack(q_raw: float, moq: int, pack_size: int) -> int:
    """Round raw reorder quantity up to pack_size and enforce MOQ."""
    if q_raw <= 0:
        return 0
    pack = max(1, int(pack_size or 1))
    moq_val = max(1, int(moq or 1))
    rounded = int(math.ceil(q_raw / pack) * pack)
    return max(moq_val, rounded)


def _get_inventory_position(
    db: Session,
    store_id: uuid.UUID,
    product_id: uuid.UUID,
    as_of: date,
) -> tuple[int, int, int, int]:
    """Return (on_hand, on_order, reserved, inventory_position)."""
    inv = db.execute(
        select(Inventory).where(
            Inventory.store_id == store_id,
            Inventory.product_id == product_id,
        )
    ).scalar_one_or_none()

    snap = db.execute(
        select(InventorySnapshot).where(
            InventorySnapshot.store_id == store_id,
            InventorySnapshot.product_id == product_id,
            InventorySnapshot.snapshot_date == as_of,
        )
    ).scalar_one_or_none()

    # Open approved POs created in the application
    approved_po_qty = db.execute(
        select(func.coalesce(func.sum(PurchaseOrderItem.quantity), 0))
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.purchase_order_id)
        .where(
            PurchaseOrder.store_id == store_id,
            PurchaseOrderItem.product_id == product_id,
            PurchaseOrder.status == "approved",
        )
    ).scalar() or 0

    if inv is not None and as_of == get_default_as_of():
        on_hand = int(inv.current_stock)
        reserved = int(inv.reserved_stock)
        on_order = int((snap.on_order if snap is not None else 0) + int(approved_po_qty))
    elif snap is not None:
        on_hand = int(snap.stock_on_hand)
        reserved = int(inv.reserved_stock) if inv is not None else 0
        on_order = int(snap.on_order)
    elif inv is not None:
        on_hand = int(inv.current_stock)
        reserved = int(inv.reserved_stock)
        on_order = int(approved_po_qty)
    else:
        on_hand, on_order, reserved = 0, 0, 0

    pos = on_hand + on_order - reserved
    return on_hand, on_order, reserved, pos


def _get_supplier_info(db: Session, product: Product) -> tuple[str | None, int]:
    if not product.supplier_id:
        return None, 5
    sup = db.execute(select(Supplier).where(Supplier.id == product.supplier_id)).scalar_one_or_none()
    if sup is None:
        return None, 5
    return sup.name, int(sup.lead_time_days)


def _get_best_forecast_series(
    db: Session,
    store_id: uuid.UUID,
    product_id: uuid.UUID,
    start_date: date,
    end_date: date,
    model_name: str = "prophet",
) -> list[Forecast]:
    run = db.execute(
        select(ForecastRun)
        .where(
            ForecastRun.store_id == store_id,
            ForecastRun.product_id == product_id,
            ForecastRun.model_name == model_name,
        )
        .order_by(ForecastRun.trained_at.desc())
        .limit(1)
    ).scalar_one_or_none()

    if run is None:
        run = db.execute(
            select(ForecastRun)
            .where(
                ForecastRun.store_id == store_id,
                ForecastRun.product_id == product_id,
            )
            .order_by(ForecastRun.trained_at.desc())
            .limit(1)
        ).scalar_one_or_none()

    if run is None:
        return []

    return list(
        db.execute(
            select(Forecast)
            .where(
                Forecast.run_id == run.id,
                Forecast.forecast_date >= start_date,
                Forecast.forecast_date <= end_date,
            )
            .order_by(Forecast.forecast_date.asc())
        ).scalars().all()
    )


def _resolve_festival(db: Session, event_id: str, as_of: date) -> Festival | None:
    try:
        uid = uuid.UUID(str(event_id))
        fest = db.execute(select(Festival).where(Festival.id == uid)).scalar_one_or_none()
        if fest is not None:
            return fest
    except (ValueError, TypeError):
        pass

    # Match by festival name (case-insensitive)
    upcoming = db.execute(
        select(Festival)
        .where(
            Festival.name.ilike(event_id.strip()),
            Festival.end_date >= as_of,
        )
        .order_by(Festival.start_date.asc())
        .limit(1)
    ).scalar_one_or_none()
    if upcoming is not None:
        return upcoming

    return db.execute(
        select(Festival)
        .where(Festival.name.ilike(event_id.strip()))
        .order_by(Festival.start_date.desc())
        .limit(1)
    ).scalar_one_or_none()


def compute_static_recommendation(
    sku: str,
    store_id: uuid.UUID | str,
    as_of: date | None = None,
    db: Session | None = None,
    Z: float = 1.65,
    review_period_days: int = 1,
) -> Recommendation:
    """Compute steady-state static reorder recommendation (Spec Section 5.3)."""
    ref_date = as_of or get_default_as_of()
    sid = uuid.UUID(str(store_id))
    owns_db = db is None
    sess = db or SessionLocal()
    try:
        prod = sess.execute(select(Product).where(Product.sku == sku)).scalar_one()
        sup_name, lead_time = _get_supplier_info(sess, prod)
        on_hand, on_order, reserved, pos = _get_inventory_position(sess, sid, prod.id, ref_date)

        d, s, lead_time, _ = compute_avg_daily_demand_and_safety(
            sess, sid, prod, ref_date, z=Z, review_period_days=review_period_days
        )
        rop = round(float(d * lead_time + s), 2)
        target = d * (lead_time + review_period_days) + s
        forecast_horizon_demand = round(float(d * (lead_time + review_period_days)), 2)

        if pos <= rop:
            q_raw = max(0.0, target - pos)
            q = apply_moq_pack(q_raw, prod.moq, prod.pack_size)
        else:
            q = 0

        if q > 0 and on_hand < d * 2:
            priority = "high"
        elif q > 0:
            priority = "medium"
        else:
            priority = "low"

        if q > 0:
            reason = (
                f"Static reorder triggered: inventory position ({pos}) <= ROP ({rop:.1f}); "
                f"avg daily demand {d:.2f}, safety stock {s:.1f}, target {target:.1f} -> order {q} units."
            )
        else:
            reason = (
                f"Stock healthy: inventory position ({pos}) > ROP ({rop:.1f}); "
                f"no reorder needed (avg daily demand {d:.2f}, safety stock {s:.1f})."
            )

        return Recommendation(
            sku=prod.sku,
            product_name=prod.name,
            category=prod.category,
            supplier_name=sup_name,
            lead_time_days=lead_time,
            unit_cost=float(prod.cost_price),
            forecast_demand=forecast_horizon_demand,
            current_stock=on_hand,
            on_order=on_order,
            reserved=reserved,
            safety_stock=round(s, 2),
            reorder_point=rop,
            reorder_qty=q,
            priority=priority,
            reason=reason,
            event=None,
            order_by=ref_date if q > 0 else None,
        )
    finally:
        if owns_db:
            sess.close()


def compute_event_recommendation(
    sku: str,
    store_id: uuid.UUID | str,
    event_id: str,
    as_of: date | None = None,
    db: Session | None = None,
    Z: float = 1.65,
    review_period_days: int = 1,
) -> Recommendation:
    """
    Compute festive (event) recommendation combined with static target (Spec Sections 5.4 & 5.5).
    """
    ref_date = as_of or get_default_as_of()
    sid = uuid.UUID(str(store_id))
    owns_db = db is None
    sess = db or SessionLocal()
    try:
        prod = sess.execute(select(Product).where(Product.sku == sku)).scalar_one()
        fest = _resolve_festival(sess, event_id, ref_date)
        if fest is None:
            return compute_static_recommendation(sku, sid, ref_date, db=sess, Z=Z, review_period_days=review_period_days)

        sup_name, lead_time = _get_supplier_info(sess, prod)
        on_hand, on_order, reserved, pos = _get_inventory_position(sess, sid, prod.id, ref_date)

        # Static baseline for combined rule (Section 5.5)
        d_static, s_static, lead_time, _ = compute_avg_daily_demand_and_safety(
            sess, sid, prod, ref_date, z=Z, review_period_days=review_period_days
        )
        rop_static = d_static * lead_time + s_static
        target_static = d_static * (lead_time + review_period_days) + s_static

        h = max(1, (fest.end_date - ref_date).days)
        fc_rows = _get_best_forecast_series(sess, sid, prod.id, ref_date, fest.end_date)
        if fc_rows:
            d_h = float(sum(float(f.predicted_qty) for f in fc_rows))
            # If forecast series covers fewer days than h+1, extrapolate remaining days using mean forecast
            expected_days = max(1, (fest.end_date - ref_date).days + 1)
            if len(fc_rows) < expected_days:
                mean_fc = d_h / len(fc_rows)
                d_h += mean_fc * (expected_days - len(fc_rows))
        else:
            d_h = float(d_static * h)

        # Past festival daily demand std (excluding stockout days)
        past_fests = sess.execute(
            select(Festival).where(
                Festival.name == fest.name,
                Festival.end_date < ref_date,
            )
        ).scalars().all()

        fest_sales: list[float] = []
        for pf in past_fests:
            rows = sess.execute(
                select(Sale.quantity_sold).where(
                    Sale.store_id == sid,
                    Sale.product_id == prod.id,
                    Sale.sale_date >= pf.start_date,
                    Sale.sale_date <= pf.end_date,
                    Sale.stockout.is_(False),
                )
            ).scalars().all()
            fest_sales.extend(float(q) for q in rows)

        if len(fest_sales) >= 2:
            sigma_fest = float(np.std(np.asarray(fest_sales, dtype=float), ddof=1))
        elif fc_rows:
            # Fallback to Prophet prediction interval half-width
            widths = [
                max(0.5, float(f.upper_bound or f.predicted_qty) - float(f.lower_bound or f.predicted_qty)) / (2.0 * 1.645)
                for f in fc_rows
            ]
            sigma_fest = float(np.mean(widths)) if widths else max(1.0, d_static * 0.4)
        else:
            sigma_fest = max(1.0, d_static * 0.4)

        s_fest = float(Z * sigma_fest * math.sqrt(h))
        target_fest = d_h + s_fest

        # Combined rule (Section 5.5): never sum the two Q values
        target_final = max(target_static, target_fest)
        q_raw = max(0.0, target_final - pos)
        q = apply_moq_pack(q_raw, prod.moq, prod.pack_size)

        order_by = fest.start_date - timedelta(days=lead_time)
        no_restock = POST_FESTIVAL_NO_RESTOCK_DAYS if ref_date >= fest.start_date - timedelta(days=2) else 0

        if q > 0 and (pos <= rop_static or order_by <= ref_date + timedelta(days=5)):
            priority = "high"
        elif q > 0:
            priority = "medium"
        else:
            priority = "low"

        reason = (
            f"Festive window ({fest.name}): forecast {d_h:.0f} units through {fest.end_date}, "
            f"festive safety stock {s_fest:.0f}, inventory position {pos} "
            f"-> reorder {q} units by {order_by} (lead time {lead_time}d)."
        )

        return Recommendation(
            sku=prod.sku,
            product_name=prod.name,
            category=prod.category,
            supplier_name=sup_name,
            lead_time_days=lead_time,
            unit_cost=float(prod.cost_price),
            forecast_demand=round(d_h, 2),
            current_stock=on_hand,
            on_order=on_order,
            reserved=reserved,
            safety_stock=round(max(s_static, s_fest), 2),
            reorder_point=round(rop_static, 2),
            reorder_qty=q,
            priority=priority,
            reason=reason,
            event=fest.name,
            order_by=order_by,
            post_festival_no_restock_days=no_restock,
        )
    finally:
        if owns_db:
            sess.close()


def compute_recommendations_batch(
    store_id: uuid.UUID | str,
    as_of: date | None = None,
    event_id: str | None = None,
    sku: str | None = None,
    db: Session | None = None,
    Z: float = 1.65,
    window_days: int = 60,
    review_period_days: int = 1,
) -> list[Recommendation]:
    """
    Batch-compute recommendations across all (or one) SKUs using 6 bulk queries
    instead of N*6 sequential queries, applying the exact same formulas as
    compute_static_recommendation and compute_event_recommendation.
    """
    ref_date = as_of or get_default_as_of()
    sid = uuid.UUID(str(store_id))
    owns_db = db is None
    sess = db or SessionLocal()
    try:
        if sku:
            return [
                compute_event_recommendation(sku, sid, event_id, as_of=ref_date, db=sess, Z=Z, review_period_days=review_period_days)
                if event_id
                else compute_static_recommendation(sku, sid, as_of=ref_date, db=sess, Z=Z, review_period_days=review_period_days)
            ]

        products = sess.execute(select(Product).order_by(Product.sku.asc())).scalars().all()
        suppliers = {s.id: s for s in sess.execute(select(Supplier)).scalars().all()}
        inv_map = {
            r.product_id: r
            for r in sess.execute(select(Inventory).where(Inventory.store_id == sid)).scalars().all()
        }
        snap_map = {
            r.product_id: r
            for r in sess.execute(
                select(InventorySnapshot).where(
                    InventorySnapshot.store_id == sid,
                    InventorySnapshot.snapshot_date == ref_date,
                )
            ).scalars().all()
        }
        po_map = {
            r[0]: int(r[1])
            for r in sess.execute(
                select(PurchaseOrderItem.product_id, func.coalesce(func.sum(PurchaseOrderItem.quantity), 0))
                .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.purchase_order_id)
                .where(PurchaseOrder.store_id == sid, PurchaseOrder.status == "approved")
                .group_by(PurchaseOrderItem.product_id)
            ).all()
        }

        start_d = ref_date - timedelta(days=max(28, min(90, window_days)) - 1)
        all_fests = sess.execute(select(Festival).order_by(Festival.start_date.asc())).scalars().all()

        sales_rows = sess.execute(
            select(Sale.product_id, Sale.sale_date, Sale.quantity_sold)
            .where(
                Sale.store_id == sid,
                Sale.sale_date >= start_d,
                Sale.sale_date <= ref_date,
                Sale.stockout.is_(False),
            )
            .order_by(Sale.sale_date.asc())
        ).all()
        sales_by_prod: dict[uuid.UUID, list[tuple[date, int]]] = defaultdict(list)
        for pid, sdate, qty in sales_rows:
            sales_by_prod[pid].append((sdate, int(qty)))

        fest = _resolve_festival(sess, event_id, ref_date) if event_id else None
        fc_by_prod: dict[uuid.UUID, list[Forecast]] = defaultdict(list)
        past_fest_sales: dict[uuid.UUID, list[float]] = defaultdict(list)

        if fest is not None:
            runs = sess.execute(
                select(ForecastRun)
                .where(ForecastRun.store_id == sid, ForecastRun.model_name == "prophet")
                .order_by(ForecastRun.trained_at.desc())
            ).scalars().all()
            run_for_prod: dict[uuid.UUID, uuid.UUID] = {}
            for r in runs:
                run_for_prod.setdefault(r.product_id, r.id)
            if run_for_prod:
                fc_rows = sess.execute(
                    select(Forecast)
                    .where(
                        Forecast.run_id.in_(list(run_for_prod.values())),
                        Forecast.forecast_date >= ref_date,
                        Forecast.forecast_date <= fest.end_date,
                    )
                    .order_by(Forecast.forecast_date.asc())
                ).scalars().all()
                run_to_prod = {v: k for k, v in run_for_prod.items()}
                for fc in fc_rows:
                    fc_by_prod[run_to_prod[fc.run_id]].append(fc)

            past_fests = [f for f in all_fests if f.name == fest.name and f.end_date < ref_date]
            if past_fests:
                min_pf = min(f.start_date for f in past_fests)
                max_pf = max(f.end_date for f in past_fests)
                pf_rows = sess.execute(
                    select(Sale.product_id, Sale.sale_date, Sale.quantity_sold)
                    .where(
                        Sale.store_id == sid,
                        Sale.sale_date >= min_pf,
                        Sale.sale_date <= max_pf,
                        Sale.stockout.is_(False),
                    )
                ).all()
                for pid, sdate, qty in pf_rows:
                    if any(pf.start_date <= sdate <= pf.end_date for pf in past_fests):
                        past_fest_sales[pid].append(float(qty))

        results: list[Recommendation] = []
        for prod in products:
            sup = suppliers.get(prod.supplier_id)
            sup_name = sup.name if sup else None
            lead_time = int(sup.lead_time_days) if sup else 5

            inv = inv_map.get(prod.id)
            snap = snap_map.get(prod.id)
            approved_po_qty = po_map.get(prod.id, 0)
            if inv is not None and ref_date == get_default_as_of():
                on_hand = int(inv.current_stock)
                reserved = int(inv.reserved_stock)
                on_order = int((snap.on_order if snap else 0) + approved_po_qty)
            elif snap is not None:
                on_hand = int(snap.stock_on_hand)
                reserved = int(inv.reserved_stock) if inv else 0
                on_order = int(snap.on_order)
            elif inv is not None:
                on_hand = int(inv.current_stock)
                reserved = int(inv.reserved_stock)
                on_order = approved_po_qty
            else:
                on_hand, on_order, reserved = 0, 0, 0
            pos = on_hand + on_order - reserved

            series = sales_by_prod.get(prod.id, [])
            vals = [q for _, q in series]
            cat_map = CATEGORY_FESTIVAL_PEAK.get(prod.category or "", {})
            factors = []
            for d, _ in series:
                fv = 1.0
                for ev in all_fests:
                    if ev.start_date <= d <= ev.end_date:
                        fv = max(fv, 1.0 + 0.5 * (cat_map.get(ev.name, 1.5) - 1.0))
                factors.append(fv)

            d_static = calculate_defestivalized_mean(vals, factors)
            s_static = calculate_safety_stock_from_series(vals, lead_time, review_period_days, Z)
            rop_static = d_static * lead_time + s_static
            target_static = d_static * (lead_time + review_period_days) + s_static

            if fest is not None:
                h = max(1, (fest.end_date - ref_date).days)
                fc_rows = fc_by_prod.get(prod.id, [])
                if fc_rows:
                    d_h = float(sum(float(f.predicted_qty) for f in fc_rows))
                    expected_days = max(1, (fest.end_date - ref_date).days + 1)
                    if len(fc_rows) < expected_days:
                        d_h += (d_h / len(fc_rows)) * (expected_days - len(fc_rows))
                else:
                    d_h = float(d_static * h)

                f_sales = past_fest_sales.get(prod.id, [])
                if len(f_sales) >= 2:
                    sigma_fest = float(np.std(np.asarray(f_sales, dtype=float), ddof=1))
                else:
                    sigma_fest = max(1.0, d_static * 0.4)
                s_fest = float(Z * sigma_fest * math.sqrt(h))
                target_final = max(target_static, d_h + s_fest)
                q = apply_moq_pack(max(0.0, target_final - pos), prod.moq, prod.pack_size)
                order_by = fest.start_date - timedelta(days=lead_time)
                no_restock = POST_FESTIVAL_NO_RESTOCK_DAYS if ref_date >= fest.start_date - timedelta(days=2) else 0
                priority = "high" if (q > 0 and (pos <= rop_static or order_by <= ref_date + timedelta(days=5))) else ("medium" if q > 0 else "low")
                reason = (
                    f"Festive window ({fest.name}): forecast {d_h:.0f} units through {fest.end_date}, "
                    f"festive safety stock {s_fest:.0f}, inventory position {pos} "
                    f"-> reorder {q} units by {order_by} (lead time {lead_time}d)."
                )
                results.append(
                    Recommendation(
                        sku=prod.sku,
                        product_name=prod.name,
                        category=prod.category,
                        supplier_name=sup_name,
                        lead_time_days=lead_time,
                        unit_cost=float(prod.cost_price),
                        forecast_demand=round(d_h, 2),
                        current_stock=on_hand,
                        on_order=on_order,
                        reserved=reserved,
                        safety_stock=round(max(s_static, s_fest), 2),
                        reorder_point=round(rop_static, 2),
                        reorder_qty=q,
                        priority=priority,
                        reason=reason,
                        event=fest.name,
                        order_by=order_by,
                        post_festival_no_restock_days=no_restock,
                    )
                )
            else:
                q = apply_moq_pack(max(0.0, target_static - pos), prod.moq, prod.pack_size) if pos <= rop_static else 0
                priority = "high" if (q > 0 and on_hand < d_static * 2) else ("medium" if q > 0 else "low")
                reason = (
                    f"Static reorder triggered: inventory position ({pos}) <= ROP ({rop_static:.1f}); "
                    f"avg daily demand {d_static:.2f}, safety stock {s_static:.1f} -> order {q} units."
                    if q > 0
                    else f"Stock healthy: inventory position ({pos}) > ROP ({rop_static:.1f}); no reorder needed."
                )
                results.append(
                    Recommendation(
                        sku=prod.sku,
                        product_name=prod.name,
                        category=prod.category,
                        supplier_name=sup_name,
                        lead_time_days=lead_time,
                        unit_cost=float(prod.cost_price),
                        forecast_demand=round(float(d_static * (lead_time + review_period_days)), 2),
                        current_stock=on_hand,
                        on_order=on_order,
                        reserved=reserved,
                        safety_stock=round(s_static, 2),
                        reorder_point=round(rop_static, 2),
                        reorder_qty=q,
                        priority=priority,
                        reason=reason,
                        event=None,
                        order_by=ref_date if q > 0 else None,
                    )
                )
        return results
    finally:
        if owns_db:
            sess.close()
