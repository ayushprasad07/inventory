"""
Purchase order management and atomic approval/rejection endpoints (Spec Phase H).

Concurrency safety:
  Approval/rejection uses a single atomic SQL statement:
    UPDATE purchase_orders
    SET status=:decision, approved_by=:user_id, approved_at=now()
    WHERE id=:po_id AND store_id=:store_id AND status='pending_approval'
    RETURNING id;
  If zero rows return and the PO exists for this store, returns 409 Conflict.
"""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user
from app.database import get_db
from app.models import (
    AgentLog,
    Approval,
    Product,
    PurchaseOrder,
    PurchaseOrderItem,
    Supplier,
    User,
)

router = APIRouter(prefix="/api/v1/purchase-orders", tags=["purchase-orders"])


class DraftPOItem(BaseModel):
    sku: str
    qty: int = Field(gt=0)


class DraftPORequest(BaseModel):
    items: list[DraftPOItem] = Field(min_length=1)


class DecisionRequest(BaseModel):
    comment: str | None = None


def _serialize_po(db: Session, po: PurchaseOrder) -> dict[str, Any]:
    sup = db.execute(select(Supplier).where(Supplier.id == po.supplier_id)).scalar_one_or_none()
    items = db.execute(
        select(PurchaseOrderItem, Product)
        .join(Product, Product.id == PurchaseOrderItem.product_id)
        .where(PurchaseOrderItem.purchase_order_id == po.id)
    ).all()
    approvals = db.execute(
        select(Approval, User.email, User.full_name)
        .join(User, User.id == Approval.user_id)
        .where(Approval.purchase_order_id == po.id)
        .order_by(Approval.decided_at.desc())
    ).all()

    return {
        "id": str(po.id),
        "store_id": str(po.store_id),
        "supplier_id": str(po.supplier_id),
        "supplier_name": sup.name if sup else "Unknown",
        "supplier_email": sup.email if sup else None,
        "lead_time_days": sup.lead_time_days if sup else 5,
        "status": po.status,
        "total_amount": float(po.total_amount),
        "created_at": po.created_at.isoformat(),
        "approved_by": str(po.approved_by) if po.approved_by else None,
        "approved_at": po.approved_at.isoformat() if po.approved_at else None,
        "items": [
            {
                "id": str(item.id),
                "sku": prod.sku,
                "product_name": prod.name,
                "category": prod.category,
                "quantity": int(item.quantity),
                "unit_price": float(item.unit_price),
                "line_total": round(int(item.quantity) * float(item.unit_price), 2),
            }
            for item, prod in items
        ],
        "approvals": [
            {
                "id": str(appr.id),
                "decision": appr.decision,
                "comment": appr.comment,
                "decided_at": appr.decided_at.isoformat(),
                "user_email": email,
                "user_name": full_name,
            }
            for appr, email, full_name in approvals
        ],
    }


def _decide_purchase_order(
    db: Session,
    current_user: User,
    po_id: str,
    decision: str,
    comment: str | None,
) -> dict[str, Any]:
    """Atomically transition a pending_approval PO to approved or rejected."""
    try:
        uid = uuid.UUID(po_id)
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid PO ID")

    row = db.execute(
        text(
            """
            UPDATE purchase_orders
            SET status = :decision,
                approved_by = :user_id,
                approved_at = now()
            WHERE id = :po_id
              AND store_id = :store_id
              AND status = 'pending_approval'
            RETURNING id
            """
        ),
        {
            "decision": decision,
            "user_id": current_user.id,
            "po_id": uid,
            "store_id": current_user.store_id,
        },
    ).fetchone()

    if row is None:
        exists = db.execute(
            select(PurchaseOrder.status).where(
                PurchaseOrder.id == uid,
                PurchaseOrder.store_id == current_user.store_id,
            )
        ).scalar_one_or_none()
        db.rollback()
        if exists is None:
            raise HTTPException(status_code=404, detail="Purchase order not found")
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Purchase order already handled (status={exists})",
        )

    db.add(
        Approval(
            id=uuid.uuid4(),
            purchase_order_id=uid,
            user_id=current_user.id,
            decision=decision,
            comment=comment,
        )
    )
    db.add(
        AgentLog(
            id=uuid.uuid4(),
            trace_id=str(uuid.uuid4()),
            store_id=current_user.store_id,
            agent="approval",
            tool=f"{decision}_purchase_order",
            args_json={"po_id": str(uid), "decision": decision},
            result_summary=f"PO {uid} {decision} by {current_user.email}",
            latency_ms=0,
        )
    )
    db.commit()

    po = db.execute(select(PurchaseOrder).where(PurchaseOrder.id == uid)).scalar_one()
    return _serialize_po(db, po)


@router.get("")
def list_purchase_orders(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    pos = db.execute(
        select(PurchaseOrder)
        .where(PurchaseOrder.store_id == current_user.store_id)
        .order_by(PurchaseOrder.created_at.desc())
    ).scalars().all()
    return {"purchase_orders": [_serialize_po(db, po) for po in pos]}


@router.post("", status_code=status.HTTP_201_CREATED)
def create_purchase_order(
    body: DraftPORequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Create draft PO(s) in pending_approval status grouped by supplier."""
    by_supplier: dict[uuid.UUID, list[tuple[Product, int]]] = {}
    for entry in body.items:
        prod = db.execute(select(Product).where(Product.sku == entry.sku)).scalar_one_or_none()
        if prod is None:
            raise HTTPException(status_code=404, detail=f"SKU {entry.sku} not found")
        if not prod.supplier_id:
            raise HTTPException(status_code=422, detail=f"SKU {entry.sku} has no supplier")
        by_supplier.setdefault(prod.supplier_id, []).append((prod, entry.qty))

    created = []
    for sup_id, items in by_supplier.items():
        po_id = uuid.uuid4()
        total = sum(float(p.cost_price) * q for p, q in items)
        po = PurchaseOrder(
            id=po_id,
            store_id=current_user.store_id,
            supplier_id=sup_id,
            status="pending_approval",
            total_amount=round(total, 2),
        )
        db.add(po)
        for p, q in items:
            db.add(
                PurchaseOrderItem(
                    id=uuid.uuid4(),
                    purchase_order_id=po_id,
                    product_id=p.id,
                    quantity=q,
                    unit_price=float(p.cost_price),
                )
            )
        db.flush()
        created.append(po)

    db.add(
        AgentLog(
            id=uuid.uuid4(),
            trace_id=str(uuid.uuid4()),
            store_id=current_user.store_id,
            agent="procurement",
            tool="create_purchase_order",
            args_json={"items": [i.model_dump() for i in body.items]},
            result_summary=f"Created {len(created)} pending PO(s)",
            latency_ms=0,
        )
    )
    db.commit()

    serialized = [_serialize_po(db, po) for po in created]
    return {"purchase_order": serialized[0], "created": serialized}


@router.get("/{po_id}")
def get_purchase_order(
    po_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        uid = uuid.UUID(po_id)
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid PO ID")

    po = db.execute(
        select(PurchaseOrder).where(
            PurchaseOrder.id == uid,
            PurchaseOrder.store_id == current_user.store_id,
        )
    ).scalar_one_or_none()
    if po is None:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    return _serialize_po(db, po)


@router.post("/{po_id}/approve")
def approve_purchase_order(
    po_id: str,
    body: DecisionRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return _decide_purchase_order(
        db, current_user, po_id, "approved", body.comment if body else None
    )


@router.post("/{po_id}/reject")
def reject_purchase_order(
    po_id: str,
    body: DecisionRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return _decide_purchase_order(
        db, current_user, po_id, "rejected", body.comment if body else None
    )
