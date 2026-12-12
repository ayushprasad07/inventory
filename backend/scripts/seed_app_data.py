"""
Seed application tables that are empty after raw data import:
  1. `inventory` for Ghaziabad Central from InventorySnapshot as of DEFAULT_AS_OF_DATE (2026-10-18)
     with computed safety_stock and reorder_point.
  2. Default users:
     - owner@kirana.in / kirana123 (owner, Ghaziabad Central)
     - manager@kirana.in / kirana123 (manager, Ghaziabad Central)
     - indirapuram@kirana.in / kirana123 (manager, Indirapuram — for cross-store isolation testing)

Usage (from backend/):
    .venv/bin/python -m scripts.seed_app_data
"""
from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date, timedelta

from sqlalchemy import select

from app.auth.security import hash_password
from app.config import settings
from app.database import SessionLocal
from app.inventory.reorder_point import CATEGORY_FESTIVAL_PEAK, calculate_defestivalized_mean
from app.inventory.safety_stock import calculate_safety_stock_from_series
from app.models import Festival, Inventory, InventorySnapshot, Product, Sale, Store, Supplier, User

MVP_STORE_NAME = "Ghaziabad Central"


def main() -> None:
    as_of = date.fromisoformat(settings.DEFAULT_AS_OF_DATE)
    start_d = as_of - timedelta(days=59)
    print(f"Seeding app data as of {as_of} ...", flush=True)
    db = SessionLocal()
    try:
        mvp_store = db.execute(select(Store).where(Store.name == MVP_STORE_NAME)).scalar_one()
        other_store = db.execute(select(Store).where(Store.name == "Indirapuram")).scalar_one()
        products = db.execute(select(Product).order_by(Product.sku.asc())).scalars().all()
        suppliers = {s.id: s for s in db.execute(select(Supplier)).scalars().all()}
        festivals = db.execute(
            select(Festival).where(Festival.end_date >= start_d, Festival.start_date <= as_of)
        ).scalars().all()

        existing_inv = {
            inv.product_id: inv
            for inv in db.execute(
                select(Inventory).where(Inventory.store_id == mvp_store.id)
            ).scalars().all()
        }
        snaps = {
            s.product_id: s
            for s in db.execute(
                select(InventorySnapshot).where(
                    InventorySnapshot.store_id == mvp_store.id,
                    InventorySnapshot.snapshot_date == as_of,
                )
            ).scalars().all()
        }

        sales_rows = db.execute(
            select(Sale.product_id, Sale.sale_date, Sale.quantity_sold)
            .where(
                Sale.store_id == mvp_store.id,
                Sale.sale_date >= start_d,
                Sale.sale_date <= as_of,
                Sale.stockout.is_(False),
            )
            .order_by(Sale.sale_date.asc())
        ).all()
        sales_by_prod: dict[uuid.UUID, list[tuple[date, int]]] = defaultdict(list)
        for pid, sdate, qty in sales_rows:
            sales_by_prod[pid].append((sdate, int(qty)))

        created_inv = 0
        for prod in products:
            snap = snaps.get(prod.id)
            on_hand = int(snap.stock_on_hand) if snap else 20
            sup = suppliers.get(prod.supplier_id)
            lead_time = int(sup.lead_time_days) if sup else 5
            series = sales_by_prod.get(prod.id, [])
            vals = [q for _, q in series]
            cat_map = CATEGORY_FESTIVAL_PEAK.get(prod.category or "", {})
            factors = []
            for d, _ in series:
                fv = 1.0
                for ev in festivals:
                    if ev.start_date <= d <= ev.end_date:
                        fv = max(fv, 1.0 + 0.5 * (cat_map.get(ev.name, 1.5) - 1.0))
                factors.append(fv)

            d_est = calculate_defestivalized_mean(vals, factors)
            s_est = calculate_safety_stock_from_series(vals, lead_time_days=lead_time, review_period_days=1, z=1.65)
            rop = int(round(d_est * lead_time + s_est))
            safety = int(round(s_est))

            if prod.id in existing_inv:
                inv = existing_inv[prod.id]
                inv.current_stock = on_hand
                inv.safety_stock = safety
                inv.reorder_point = rop
            else:
                db.add(
                    Inventory(
                        id=uuid.uuid4(),
                        store_id=mvp_store.id,
                        product_id=prod.id,
                        current_stock=on_hand,
                        reserved_stock=0,
                        safety_stock=safety,
                        reorder_point=rop,
                    )
                )
                created_inv += 1

        demo_users = [
            ("owner@kirana.in", "kirana123", "Rajesh Sharma (Owner)", "owner", mvp_store.id),
            ("manager@kirana.in", "kirana123", "Amit Verma (Manager)", "manager", mvp_store.id),
            ("indirapuram@kirana.in", "kirana123", "Priya Gupta (Indirapuram)", "manager", other_store.id),
        ]
        created_users = 0
        for email, pwd, full_name, role, sid in demo_users:
            u = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
            if u is None:
                db.add(
                    User(
                        id=uuid.uuid4(),
                        email=email,
                        hashed_password=hash_password(pwd),
                        full_name=full_name,
                        role=role,
                        store_id=sid,
                        is_active=True,
                    )
                )
                created_users += 1

        db.commit()
        print(f"Seeded {created_inv} inventory rows (total {len(products)}) as of {as_of}, and {created_users} users.")
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
