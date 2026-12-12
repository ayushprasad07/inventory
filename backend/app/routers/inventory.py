"""Inventory, recommendations, alerts, and store overview endpoints."""
from __future__ import annotations

from datetime import date, timedelta
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user
from app.config import settings
from app.database import get_db
from app.inventory.reorder_optimizer import (
    compute_recommendations_batch,
)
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
    Store,
    Supplier,
    User,
)

router = APIRouter(prefix="/api/v1", tags=["inventory"])


@router.get("/store/overview")
def store_overview(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Overview metrics for dashboard and settings (strictly scoped to session store_id)."""
    sid = current_user.store_id
    store = db.execute(select(Store).where(Store.id == sid)).scalar_one()

    inv_rows = db.execute(
        select(Inventory, Product, Supplier)
        .join(Product, Product.id == Inventory.product_id)
        .outerjoin(Supplier, Supplier.id == Product.supplier_id)
        .where(Inventory.store_id == sid)
        .order_by(Product.sku.asc())
    ).all()

    total_products = len(inv_rows)
    low_stock_items = []
    inventory_value = 0.0
    for inv, prod, sup in inv_rows:
        pos = int(inv.current_stock) - int(inv.reserved_stock)
        inventory_value += int(inv.current_stock) * float(prod.cost_price)
        if pos <= int(inv.reorder_point):
            low_stock_items.append({
                "sku": prod.sku,
                "name": prod.name,
                "category": prod.category,
                "current_stock": int(inv.current_stock),
                "reorder_point": int(inv.reorder_point),
                "safety_stock": int(inv.safety_stock),
                "supplier": sup.name if sup else None,
            })

    pending_pos_count = db.execute(
        select(func.count(PurchaseOrder.id)).where(
            PurchaseOrder.store_id == sid,
            PurchaseOrder.status == "pending_approval",
        )
    ).scalar() or 0

    suppliers = db.execute(select(Supplier).order_by(Supplier.name.asc())).scalars().all()
    store_users = db.execute(
        select(User).where(User.store_id == sid).order_by(User.created_at.asc())
    ).scalars().all()

    return {
        "store": {
            "id": str(store.id),
            "name": store.name,
            "currency": store.currency,
            "timezone": store.timezone,
            "as_of": settings.DEFAULT_AS_OF_DATE,
        },
        "total_products": total_products,
        "low_stock_count": len(low_stock_items),
        "inventory_value": round(inventory_value, 2),
        "pending_pos_count": int(pending_pos_count),
        "attention_list": low_stock_items[:12],
        "suppliers": [
            {
                "id": str(s.id),
                "name": s.name,
                "email": s.email,
                "contact_number": s.contact_number,
                "lead_time_days": s.lead_time_days,
                "credit_terms_days": s.credit_terms_days,
            }
            for s in suppliers
        ],
        "users": [
            {
                "id": str(u.id),
                "email": u.email,
                "full_name": u.full_name,
                "role": u.role,
                "is_active": u.is_active,
            }
            for u in store_users
        ],
    }


@router.get("/inventory")
def list_inventory(
    search: str | None = Query(default=None),
    category: str | None = Query(default=None),
    status_filter: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    sid = current_user.store_id
    rows = db.execute(
        select(Inventory, Product, Supplier)
        .join(Product, Product.id == Inventory.product_id)
        .outerjoin(Supplier, Supplier.id == Product.supplier_id)
        .where(Inventory.store_id == sid)
        .order_by(Product.sku.asc())
    ).all()

    # Open approved PO quantities
    po_rows = db.execute(
        select(PurchaseOrderItem.product_id, func.sum(PurchaseOrderItem.quantity))
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.purchase_order_id)
        .where(PurchaseOrder.store_id == sid, PurchaseOrder.status == "approved")
        .group_by(PurchaseOrderItem.product_id)
    ).all()
    on_order_map = {r[0]: int(r[1]) for r in po_rows}

    items = []
    for inv, prod, sup in rows:
        on_hand = int(inv.current_stock)
        reserved = int(inv.reserved_stock)
        on_order = on_order_map.get(prod.id, 0)
        rop = int(inv.reorder_point)
        safety = int(inv.safety_stock)
        pos = on_hand + on_order - reserved

        if pos <= safety:
            inv_status = "critical"
        elif pos <= rop:
            inv_status = "low"
        else:
            inv_status = "healthy"

        if search:
            q = search.lower()
            if q not in prod.sku.lower() and q not in prod.name.lower():
                continue
        if category and category != "All" and prod.category != category:
            continue
        if status_filter and status_filter != "all" and inv_status != status_filter:
            continue

        items.append({
            "sku": prod.sku,
            "product_id": str(prod.id),
            "name": prod.name,
            "category": prod.category,
            "current_stock": on_hand,
            "reserved_stock": reserved,
            "on_order": on_order,
            "inventory_position": pos,
            "safety_stock": safety,
            "reorder_point": rop,
            "cost_price": float(prod.cost_price),
            "selling_price": float(prod.selling_price),
            "moq": prod.moq,
            "pack_size": prod.pack_size,
            "supplier_name": sup.name if sup else None,
            "lead_time_days": sup.lead_time_days if sup else 5,
            "status": inv_status,
        })

    return {"items": items, "total": len(items)}


@router.get("/inventory/recommendations")
def get_recommendations(
    event: str | None = Query(default=None),
    as_of: date | None = Query(default=None),
    sku: str | None = Query(default=None),
    include_zero: bool = Query(default=False),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Compute reorder recommendations for the authenticated store.
    store_id is ALWAYS taken from current_user.store_id (never from query/body).
    """
    sid = current_user.store_id
    ref_date = as_of or date.fromisoformat(settings.DEFAULT_AS_OF_DATE)

    if sku:
        exists = db.execute(select(Product.id).where(Product.sku == sku)).scalar_one_or_none()
        if exists is None:
            raise HTTPException(status_code=404, detail=f"SKU {sku} not found")

    all_recs = compute_recommendations_batch(
        store_id=sid,
        as_of=ref_date,
        event_id=event,
        sku=sku,
        db=db,
    )
    recs = [
        rec.to_dict()
        for rec in all_recs
        if include_zero or rec.reorder_qty > 0
    ]

    priority_rank = {"high": 0, "medium": 1, "low": 2}
    recs.sort(key=lambda r: (priority_rank.get(r["priority"], 3), -r["reorder_qty"]))
    return {
        "store_id": str(sid),
        "as_of": ref_date.isoformat(),
        "event": event,
        "count": len(recs),
        "recommendations": recs,
    }


@router.get("/inventory/{sku}/history")
def get_sku_history(
    sku: str,
    days: int = Query(default=60, ge=7, le=365),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    sid = current_user.store_id
    prod = db.execute(select(Product).where(Product.sku == sku)).scalar_one_or_none()
    if prod is None:
        raise HTTPException(status_code=404, detail=f"SKU {sku} not found")

    as_of = date.fromisoformat(settings.DEFAULT_AS_OF_DATE)
    start_d = as_of - timedelta(days=days - 1)

    sales = db.execute(
        select(Sale)
        .where(
            Sale.store_id == sid,
            Sale.product_id == prod.id,
            Sale.sale_date >= start_d,
            Sale.sale_date <= as_of,
        )
        .order_by(Sale.sale_date.asc())
    ).scalars().all()

    snaps = {
        s.snapshot_date: s
        for s in db.execute(
            select(InventorySnapshot).where(
                InventorySnapshot.store_id == sid,
                InventorySnapshot.product_id == prod.id,
                InventorySnapshot.snapshot_date >= start_d,
                InventorySnapshot.snapshot_date <= as_of,
            )
        ).scalars().all()
    }

    history = []
    for s in sales:
        sn = snaps.get(s.sale_date)
        history.append({
            "date": s.sale_date.isoformat(),
            "units_sold": int(s.quantity_sold),
            "stockout": bool(s.stockout),
            "promotion": bool(s.promotion),
            "stock_on_hand": int(sn.stock_on_hand) if sn else None,
            "on_order": int(sn.on_order) if sn else 0,
        })

    return {
        "sku": prod.sku,
        "name": prod.name,
        "category": prod.category,
        "history": history,
    }


@router.get("/alerts")
def get_alerts(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Low stock, upcoming festive demand spikes, and overstock alerts."""
    sid = current_user.store_id
    as_of = date.fromisoformat(settings.DEFAULT_AS_OF_DATE)
    start_trail = as_of - timedelta(days=28)

    inv_rows = db.execute(
        select(Inventory, Product)
        .join(Product, Product.id == Inventory.product_id)
        .where(Inventory.store_id == sid)
    ).all()

    # Trailing 28d average daily sales per product
    avg_sales_rows = db.execute(
        select(Sale.product_id, func.avg(Sale.quantity_sold))
        .where(
            Sale.store_id == sid,
            Sale.sale_date >= start_trail,
            Sale.sale_date <= as_of,
            Sale.stockout.is_(False),
        )
        .group_by(Sale.product_id)
    ).all()
    avg_map = {r[0]: float(r[1]) for r in avg_sales_rows}

    # Upcoming 21d forecast mean per product
    fc_runs = db.execute(
        select(ForecastRun).where(
            ForecastRun.store_id == sid,
            ForecastRun.model_name == "prophet",
        )
    ).scalars().all()
    run_to_prod = {r.id: r.product_id for r in fc_runs}
    fc_rows = []
    if run_to_prod:
        fc_rows = db.execute(
            select(Forecast.run_id, func.avg(Forecast.predicted_qty))
            .where(
                Forecast.run_id.in_(list(run_to_prod.keys())),
                Forecast.forecast_date >= as_of,
                Forecast.forecast_date <= as_of + timedelta(days=21),
            )
            .group_by(Forecast.run_id)
        ).all()
    fc_avg_map = {run_to_prod[r[0]]: float(r[1]) for r in fc_rows}

    alerts = []
    for inv, prod in inv_rows:
        stock = int(inv.current_stock)
        rop = int(inv.reorder_point)
        avg_d = avg_map.get(prod.id, 1.0)
        fc_d = fc_avg_map.get(prod.id, avg_d)

        if stock <= rop:
            alerts.append({
                "id": f"low-{prod.sku}",
                "type": "low_stock",
                "severity": "high" if stock <= int(inv.safety_stock) else "medium",
                "sku": prod.sku,
                "product_name": prod.name,
                "message": f"{prod.name} stock ({stock}) is at or below ROP ({rop}).",
                "metric": stock,
                "threshold": rop,
            })

        if avg_d > 0.5 and fc_d >= 1.35 * avg_d:
            pct = round((fc_d / avg_d - 1.0) * 100)
            alerts.append({
                "id": f"spike-{prod.sku}",
                "type": "demand_spike",
                "severity": "medium",
                "sku": prod.sku,
                "product_name": prod.name,
                "message": f"Forecast demand for {prod.name} is +{pct}% above trailing 28d average ({fc_d:.1f}/day vs {avg_d:.1f}/day).",
                "metric": round(fc_d, 1),
                "threshold": round(avg_d, 1),
            })

        cover_days = stock / max(avg_d, 0.1)
        if cover_days > 25:
            alerts.append({
                "id": f"over-{prod.sku}",
                "type": "overstock",
                "severity": "low",
                "sku": prod.sku,
                "product_name": prod.name,
                "message": f"{prod.name} has ~{int(round(cover_days))} days of cover ({stock} units on hand).",
                "metric": round(cover_days, 1),
                "threshold": 25,
            })

    severity_rank = {"high": 0, "medium": 1, "low": 2}
    alerts.sort(key=lambda a: (severity_rank.get(a["severity"], 3), a["sku"]))
    return {"count": len(alerts), "alerts": alerts}
