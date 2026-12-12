"""
Agent tools (Spec Section 6 E1).

Every tool is a plain Python function with a typed signature.
NONE accepts `store_id` as an argument — store_id is injected strictly
from the authenticated session via a ContextVar (or explicit ToolContext).
Every tool call logs an AgentLog row (with store_id redacted from args_json).
"""
from __future__ import annotations

import contextvars
import json
import time
import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal
from app.inventory.reorder_optimizer import (
    compute_event_recommendation,
    compute_static_recommendation,
    get_default_as_of,
)
from app.models import (
    AgentLog,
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
from app.rag.retriever import retrieve as rag_retrieve


@dataclass
class ToolContext:
    db: Session
    store_id: uuid.UUID
    trace_id: str
    agent_name: str = "agent"
    as_of: date | None = None
    user_id: uuid.UUID | None = None


_tool_ctx: contextvars.ContextVar[ToolContext | None] = contextvars.ContextVar("agent_tool_ctx", default=None)


def set_tool_context(ctx: ToolContext) -> contextvars.Token:
    return _tool_ctx.set(ctx)


def reset_tool_context(token: contextvars.Token) -> None:
    _tool_ctx.reset(token)


def get_tool_context() -> ToolContext:
    ctx = _tool_ctx.get()
    if ctx is None:
        raise RuntimeError("ToolContext not set; tools must run within an authenticated session context")
    return ctx


def _log_tool_call(
    ctx: ToolContext,
    tool_name: str,
    args: dict[str, Any],
    result: Any,
    latency_ms: int,
    token_usage: dict[str, Any] | None = None,
) -> None:
    redacted_args = {k: v for k, v in args.items() if k != "store_id"}
    summary = json.dumps(result, default=str)
    if len(summary) > 1000:
        summary = summary[:997] + "..."
    ctx.db.add(
        AgentLog(
            id=uuid.uuid4(),
            trace_id=ctx.trace_id,
            store_id=ctx.store_id,
            agent=ctx.agent_name,
            tool=tool_name,
            args_json=redacted_args,
            result_summary=summary,
            latency_ms=latency_ms,
            token_usage_json=token_usage,
        )
    )
    ctx.db.flush()


def _resolve_product(db: Session, sku_or_name: str) -> Product:
    term = sku_or_name.strip()
    prod = db.execute(select(Product).where(Product.sku.ilike(term))).scalar_one_or_none()
    if prod is not None:
        return prod
    prod = db.execute(select(Product).where(Product.name.ilike(f"%{term}%")).limit(1)).scalar_one_or_none()
    if prod is not None:
        return prod
    raise ValueError(f"Unknown SKU or product: {sku_or_name}")


def get_stock(sku: str) -> dict[str, Any]:
    """Read current on-hand, reserved, on-order, and inventory position for a SKU."""
    t0 = time.perf_counter()
    ctx = get_tool_context()
    as_of = ctx.as_of or get_default_as_of()
    prod = _resolve_product(ctx.db, sku)

    inv = ctx.db.execute(
        select(Inventory).where(
            Inventory.store_id == ctx.store_id,
            Inventory.product_id == prod.id,
        )
    ).scalar_one_or_none()

    snap = ctx.db.execute(
        select(InventorySnapshot).where(
            InventorySnapshot.store_id == ctx.store_id,
            InventorySnapshot.product_id == prod.id,
            InventorySnapshot.snapshot_date == as_of,
        )
    ).scalar_one_or_none()

    approved_po_qty = ctx.db.execute(
        select(func.coalesce(func.sum(PurchaseOrderItem.quantity), 0))
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.purchase_order_id)
        .where(
            PurchaseOrder.store_id == ctx.store_id,
            PurchaseOrderItem.product_id == prod.id,
            PurchaseOrder.status == "approved",
        )
    ).scalar() or 0

    on_hand = int(inv.current_stock) if inv is not None else (int(snap.stock_on_hand) if snap else 0)
    reserved = int(inv.reserved_stock) if inv is not None else 0
    on_order = int((snap.on_order if snap else 0) + int(approved_po_qty))
    res = {
        "sku": prod.sku,
        "product_name": prod.name,
        "on_hand": on_hand,
        "reserved": reserved,
        "on_order": on_order,
        "inventory_position": on_hand + on_order - reserved,
    }
    _log_tool_call(ctx, "get_stock", {"sku": prod.sku}, res, int((time.perf_counter() - t0) * 1000))
    return res


def forecast_demand(sku: str, days: int = 21) -> dict[str, Any]:
    """Return daily and total demand forecast for a SKU from stored forecast runs."""
    t0 = time.perf_counter()
    ctx = get_tool_context()
    as_of = ctx.as_of or get_default_as_of()
    prod = _resolve_product(ctx.db, sku)

    run = ctx.db.execute(
        select(ForecastRun)
        .where(
            ForecastRun.store_id == ctx.store_id,
            ForecastRun.product_id == prod.id,
            ForecastRun.model_name == "prophet",
        )
        .order_by(ForecastRun.trained_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    if run is None:
        run = ctx.db.execute(
            select(ForecastRun)
            .where(ForecastRun.store_id == ctx.store_id, ForecastRun.product_id == prod.id)
            .order_by(ForecastRun.trained_at.desc())
            .limit(1)
        ).scalar_one_or_none()

    end_d = as_of + timedelta(days=max(1, int(days)) - 1)
    rows = []
    if run is not None:
        fc_rows = ctx.db.execute(
            select(Forecast)
            .where(
                Forecast.run_id == run.id,
                Forecast.forecast_date >= as_of,
                Forecast.forecast_date <= end_d,
            )
            .order_by(Forecast.forecast_date.asc())
        ).scalars().all()
        rows = [
            {
                "ds": f.forecast_date.isoformat(),
                "yhat": round(float(f.predicted_qty), 2),
                "yhat_lower": round(float(f.lower_bound or 0), 2),
                "yhat_upper": round(float(f.upper_bound or f.predicted_qty), 2),
            }
            for f in fc_rows
        ]

    total = round(sum(r["yhat"] for r in rows), 2)
    lower = round(sum(r["yhat_lower"] for r in rows), 2)
    upper = round(sum(r["yhat_upper"] for r in rows), 2)
    res = {
        "sku": prod.sku,
        "product_name": prod.name,
        "days": int(days),
        "model": run.model_name if run else "none",
        "daily": rows,
        "total": total,
        "lower": lower,
        "upper": upper,
    }
    _log_tool_call(ctx, "forecast_demand", {"sku": prod.sku, "days": days}, res, int((time.perf_counter() - t0) * 1000))
    return res


def get_sales_history(sku: str, days: int = 30) -> list[dict[str, Any]]:
    """Return trailing daily sales history for a SKU."""
    t0 = time.perf_counter()
    ctx = get_tool_context()
    as_of = ctx.as_of or get_default_as_of()
    prod = _resolve_product(ctx.db, sku)
    start_d = as_of - timedelta(days=max(1, int(days)) - 1)

    rows = ctx.db.execute(
        select(Sale)
        .where(
            Sale.store_id == ctx.store_id,
            Sale.product_id == prod.id,
            Sale.sale_date >= start_d,
            Sale.sale_date <= as_of,
        )
        .order_by(Sale.sale_date.asc())
    ).scalars().all()

    res = [
        {
            "date": s.sale_date.isoformat(),
            "units_sold": int(s.quantity_sold),
            "stockout": bool(s.stockout),
        }
        for s in rows
    ]
    _log_tool_call(ctx, "get_sales_history", {"sku": prod.sku, "days": days}, res, int((time.perf_counter() - t0) * 1000))
    return res


def get_supplier_details(sku: str) -> dict[str, Any]:
    """Return supplier name, lead time, MOQ, pack size, and contact email for a SKU."""
    t0 = time.perf_counter()
    ctx = get_tool_context()
    prod = _resolve_product(ctx.db, sku)
    sup = None
    if prod.supplier_id:
        sup = ctx.db.execute(select(Supplier).where(Supplier.id == prod.supplier_id)).scalar_one_or_none()

    res = {
        "sku": prod.sku,
        "product_name": prod.name,
        "supplier_id": str(sup.id) if sup else None,
        "name": sup.name if sup else "Default Supplier",
        "lead_time_days": int(sup.lead_time_days) if sup else 5,
        "moq": int(prod.moq),
        "pack_size": int(prod.pack_size),
        "email": sup.email if sup else None,
        "credit_terms_days": int(sup.credit_terms_days) if sup else 0,
    }
    _log_tool_call(ctx, "get_supplier_details", {"sku": prod.sku}, res, int((time.perf_counter() - t0) * 1000))
    return res


def calculate_reorder(sku: str, event_id: Optional[str] = None) -> dict[str, Any]:
    """
    Compute static or festive reorder Recommendation for a SKU.
    Never accepts or reads store_id from arguments.
    """
    t0 = time.perf_counter()
    ctx = get_tool_context()
    as_of = ctx.as_of or get_default_as_of()
    prod = _resolve_product(ctx.db, sku)

    if event_id:
        rec = compute_event_recommendation(prod.sku, ctx.store_id, event_id, as_of=as_of, db=ctx.db)
    else:
        rec = compute_static_recommendation(prod.sku, ctx.store_id, as_of=as_of, db=ctx.db)

    res = rec.to_dict()
    _log_tool_call(
        ctx,
        "calculate_reorder",
        {"sku": prod.sku, "event_id": event_id},
        res,
        int((time.perf_counter() - t0) * 1000),
    )
    return res


def get_low_stock_items() -> list[str]:
    """Return SKUs where inventory position <= reorder point for the current store."""
    t0 = time.perf_counter()
    ctx = get_tool_context()
    rows = ctx.db.execute(
        select(Product.sku, Inventory.current_stock, Inventory.reserved_stock, Inventory.reorder_point)
        .join(Inventory, Inventory.product_id == Product.id)
        .where(Inventory.store_id == ctx.store_id)
        .order_by(Product.sku.asc())
    ).all()

    low_skus = [
        r.sku
        for r in rows
        if (int(r.current_stock) - int(r.reserved_stock)) <= int(r.reorder_point)
    ]
    _log_tool_call(ctx, "get_low_stock_items", {}, low_skus, int((time.perf_counter() - t0) * 1000))
    return low_skus


def draft_purchase_order(items: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Create a PurchaseOrder (and PurchaseOrderItem rows) in status='pending_approval'.
    `items` is a list of {sku, qty}. Never finalizes or approves without human action.
    """
    t0 = time.perf_counter()
    ctx = get_tool_context()
    if not items:
        raise ValueError("Cannot draft an empty purchase order")

    resolved: list[tuple[Product, int]] = []
    for item in items:
        prod = _resolve_product(ctx.db, str(item["sku"]))
        qty = int(item["qty"])
        if qty <= 0:
            continue
        resolved.append((prod, qty))

    if not resolved:
        raise ValueError("No positive quantities provided for purchase order")

    # Group by supplier (create one PO per supplier; return primary + all created)
    by_supplier: dict[uuid.UUID, list[tuple[Product, int]]] = {}
    for prod, qty in resolved:
        if not prod.supplier_id:
            raise ValueError(f"Product {prod.sku} has no supplier configured")
        by_supplier.setdefault(prod.supplier_id, []).append((prod, qty))

    created_pos: list[dict[str, Any]] = []
    for sup_id, sup_items in by_supplier.items():
        sup = ctx.db.execute(select(Supplier).where(Supplier.id == sup_id)).scalar_one()
        po_id = uuid.uuid4()
        total_amount = sum(float(p.cost_price) * qty for p, qty in sup_items)
        po = PurchaseOrder(
            id=po_id,
            store_id=ctx.store_id,
            supplier_id=sup_id,
            status="pending_approval",
            total_amount=round(total_amount, 2),
        )
        ctx.db.add(po)
        item_summaries = []
        for prod, qty in sup_items:
            ctx.db.add(
                PurchaseOrderItem(
                    id=uuid.uuid4(),
                    purchase_order_id=po_id,
                    product_id=prod.id,
                    quantity=qty,
                    unit_price=float(prod.cost_price),
                )
            )
            item_summaries.append({
                "sku": prod.sku,
                "product_name": prod.name,
                "qty": qty,
                "unit_price": float(prod.cost_price),
                "line_total": round(float(prod.cost_price) * qty, 2),
            })
        created_pos.append({
            "po_id": str(po_id),
            "status": "pending_approval",
            "supplier_id": str(sup_id),
            "supplier_name": sup.name,
            "total_amount": round(total_amount, 2),
            "items": item_summaries,
        })

    ctx.db.commit()
    primary = created_pos[0]
    if len(created_pos) > 1:
        primary["additional_pos"] = created_pos[1:]

    _log_tool_call(
        ctx,
        "draft_purchase_order",
        {"items": [{"sku": p.sku, "qty": q} for p, q in resolved]},
        primary,
        int((time.perf_counter() - t0) * 1000),
    )
    return primary


def search_documents(query: str) -> list[dict[str, Any]]:
    """Search uploaded supplier documents in the authenticated store's FAISS index."""
    t0 = time.perf_counter()
    ctx = get_tool_context()
    chunks = rag_retrieve(query=query, store_id=str(ctx.store_id), top_k=5)
    res = [
        {
            "text": c["text"],
            "doc_id": c["doc_id"],
            "score": c["score"],
            "filename": c.get("filename"),
        }
        for c in chunks
    ]
    _log_tool_call(ctx, "search_documents", {"query": query}, res, int((time.perf_counter() - t0) * 1000))
    return res
