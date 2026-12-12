"""
Import the synthetic dataset into Neon.

Only imports one store ("Ghaziabad Central") for the MVP; the other three
stores exist as master data (so multi-store later is a filter change, not a
schema change) but their sales rows are skipped.

Usage (from backend/, with venv active):
    python -m scripts.import_dataset
"""
import uuid
from pathlib import Path

import pandas as pd
from sqlalchemy import insert

from app.database import SessionLocal
from app.models import Store, Supplier, Product, Sale, InventorySnapshot, Festival

RAW = Path(__file__).resolve().parent.parent / "data" / "raw"
MVP_STORE_NAME = "Ghaziabad Central"


def U(s):
    """Cast a string UUID to uuid.UUID; pass through if already a UUID."""
    return uuid.UUID(s) if isinstance(s, str) else s


def main():
    # ---- Load raw files ----------------------------------------------------
    stores_df = pd.read_csv(RAW / "stores.csv")
    suppliers_df = pd.read_csv(RAW / "suppliers.csv")
    products_df = pd.read_csv(RAW / "products.csv")
    festivals_df = pd.read_csv(RAW / "festivals.csv")
    sales_df = pd.read_parquet(RAW / "daily_sales.parquet")

    # ---- Resolve MVP store -------------------------------------------------
    match = stores_df[stores_df["name"] == MVP_STORE_NAME]
    if match.empty:
        raise SystemExit(
            f"Store '{MVP_STORE_NAME}' not found in stores.csv. "
            f"Available: {stores_df['name'].tolist()}"
        )
    mvp_store_id = match["id"].iloc[0]
    print(f"MVP store: {MVP_STORE_NAME} ({mvp_store_id})")

    db = SessionLocal()
    try:
        # ---- Guard against double-import -----------------------------------
        if db.query(Store).count() > 0:
            raise SystemExit(
                "Database already seeded. Aborting. "
                "To reset: TRUNCATE stores, suppliers, products, festivals, "
                "sales, inventory_snapshots CASCADE;"
            )

        # ---- 1. Stores (all 4, master data only) ---------------------------
        for _, r in stores_df.iterrows():
            db.add(Store(
                id=U(r["id"]),
                name=r["name"],
                currency="INR",
                timezone="Asia/Kolkata",
            ))
        db.flush()
        print(f"  inserted {len(stores_df)} stores")

        # ---- 2. Suppliers --------------------------------------------------
        for _, r in suppliers_df.iterrows():
            db.add(Supplier(
                id=U(r["id"]),
                name=r["name"],
                email=r["email"] if pd.notna(r.get("email")) else None,
                contact_number=(
                    r["contact_number"] if pd.notna(r.get("contact_number")) else None
                ),
                lead_time_days=int(r["lead_time_days"]),
                credit_terms_days=int(r.get("credit_terms_days", 0)),
                min_order_qty=None,
                pack_size=None,
            ))
        db.flush()
        print(f"  inserted {len(suppliers_df)} suppliers")

        # ---- 3. Products ---------------------------------------------------
        for _, r in products_df.iterrows():
            db.add(Product(
                id=U(r["id"]),
                sku=r["sku"],
                name=r["name"],
                category=r["category"],
                cost_price=float(r["cost_price"]),
                selling_price=float(r["selling_price"]),
                supplier_id=U(r["supplier_id"]),
                moq=int(r["moq"]),
                pack_size=int(r["pack_size"]),
            ))
        db.flush()
        print(f"  inserted {len(products_df)} products")

        # ---- 4. Festivals --------------------------------------------------
        for _, r in festivals_df.iterrows():
            db.add(Festival(
                id=U(r["id"]),
                name=r["name"],
                start_date=pd.to_datetime(r["start_date"]).date(),
                end_date=pd.to_datetime(r["end_date"]).date(),
                category=None,
                demand_effect=None,
            ))
        db.flush()
        print(f"  inserted {len(festivals_df)} festivals")

        # ---- 5. Sales + InventorySnapshots (MVP store only) ----------------
        sku_to_pid = dict(zip(products_df["sku"], products_df["id"]))
        df = sales_df[sales_df["store_id"] == mvp_store_id].copy()
        print(f"  sales rows for MVP store: {len(df):,}")

        if df.empty:
            raise SystemExit(
                "No sales rows for MVP store. Check store_id values in parquet."
            )

        df["product_id"] = df["sku"].map(sku_to_pid)
        if df["product_id"].isna().any():
            missing = df.loc[df["product_id"].isna(), "sku"].unique()[:5]
            raise SystemExit(f"SKU(s) missing from products.csv: {missing}")
        df["sale_date"] = pd.to_datetime(df["date"]).dt.date

        sales_records = [
            {
                "store_id": U(r.store_id),
                "product_id": U(r.product_id),
                "sale_date": r.sale_date,
                "quantity_sold": int(r.units_sold),
                "selling_price": float(r.selling_price),
                "promotion": bool(r.promotion),
                "latent_demand": int(r.latent_demand),
                "stockout": bool(r.stockout),
                "discount_pct": float(r.discount_pct),
                "split": r.split,
            }
            for r in df.itertuples()
        ]

        snap_records = [
            {
                "store_id": U(r.store_id),
                "product_id": U(r.product_id),
                "snapshot_date": r.sale_date,
                "stock_on_hand": int(r.stock_on_hand),
                "on_order": int(r.on_order),
            }
            for r in df.itertuples()
        ]

        BATCH = 5000
        for i in range(0, len(sales_records), BATCH):
            db.execute(insert(Sale), sales_records[i : i + BATCH])
            print(
                f"    sales {min(i + BATCH, len(sales_records)):,}"
                f"/{len(sales_records):,}"
            )
        for i in range(0, len(snap_records), BATCH):
            db.execute(insert(InventorySnapshot), snap_records[i : i + BATCH])
            print(
                f"    snapshots {min(i + BATCH, len(snap_records)):,}"
                f"/{len(snap_records):,}"
            )

        db.commit()
        print(
            f"\nImported: {len(sales_records):,} sales, "
            f"{len(snap_records):,} snapshots, "
            f"{len(products_df)} products, "
            f"{len(suppliers_df)} suppliers, "
            f"{len(festivals_df)} festivals, "
            f"{len(stores_df)} stores."
        )

    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()