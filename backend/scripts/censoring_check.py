"""
Censoring sanity check (Spec Step C5).

Simulates the reorder engine over the test window (2026-09-01 .. 2026-11-30)
for Ghaziabad Central using actual daily latent demand, supplier lead times,
safety stock (excluding stockout days), ROP, and festive + static targets, and
compares the simulated stockout rate against the generator's actual stockout rate (~4.8%).

Usage (from backend/):
    .venv/bin/python -m scripts.censoring_check
"""
from __future__ import annotations

import math
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import select

from app.database import SessionLocal
from app.inventory.reorder_optimizer import apply_moq_pack
from app.inventory.reorder_point import calculate_defestivalized_mean, CATEGORY_FESTIVAL_PEAK
from app.inventory.safety_stock import calculate_safety_stock_from_series
from app.models import Festival, Forecast, ForecastRun, Product, Sale, Store, Supplier

REPORT_PATH = Path(__file__).resolve().parent.parent / "data" / "processed" / "censoring_report.md"


def main() -> None:
    db = SessionLocal()
    try:
        store = db.execute(select(Store).where(Store.name == "Ghaziabad Central")).scalar_one()
        products = db.execute(select(Product).order_by(Product.sku.asc())).scalars().all()
        suppliers = {s.id: s for s in db.execute(select(Supplier)).scalars().all()}
        festivals = db.execute(select(Festival).order_by(Festival.start_date.asc())).scalars().all()

        # Load sales (2026-06-01 .. 2026-11-30) for trailing window + test simulation
        sales_rows = db.execute(
            select(
                Sale.product_id,
                Sale.sale_date,
                Sale.quantity_sold,
                Sale.latent_demand,
                Sale.stockout,
            ).where(
                Sale.store_id == store.id,
                Sale.sale_date >= date(2026, 6, 1),
            )
        ).all()
        sales_df = pd.DataFrame(
            sales_rows,
            columns=["product_id", "sale_date", "quantity_sold", "latent_demand", "stockout"],
        )

        # Load Prophet forecasts for test window
        runs = db.execute(
            select(ForecastRun).where(
                ForecastRun.store_id == store.id,
                ForecastRun.model_name == "prophet",
            )
        ).scalars().all()
        run_to_prod = {r.id: r.product_id for r in runs}
        fc_rows = db.execute(
            select(Forecast.run_id, Forecast.forecast_date, Forecast.predicted_qty).where(
                Forecast.run_id.in_(list(run_to_prod.keys()))
            )
        ).all()
        fc_map: dict[tuple, float] = {}
        for r in fc_rows:
            fc_map[(run_to_prod[r.run_id], r.forecast_date)] = float(r.predicted_qty)

        # Generator actual stockout rate in test window
        test_sales = sales_df[sales_df["sale_date"] >= date(2026, 9, 1)]
        actual_test_stockout_rate = float(test_sales["stockout"].mean())
        all_sales_stockout_rate = float(
            db.execute(
                select(Sale.stockout).where(Sale.store_id == store.id, Sale.split != "warmup")
            ).scalars().all().__len__()
        )

        sim_days = pd.date_range("2026-09-01", "2026-11-30", freq="D").date
        total_sku_days = 0
        sim_stockouts = 0
        rop_triggers = 0

        for prod in products:
            sup = suppliers.get(prod.supplier_id)
            lead_time = int(sup.lead_time_days) if sup else 5
            psales = sales_df[sales_df["product_id"] == prod.id].sort_values("sale_date")
            by_date = {r.sale_date: r for r in psales.itertuples()}

            # Initialize on_hand on 2026-09-01 from trailing mean * (lead_time + 5)
            pre = psales[(psales["sale_date"] < date(2026, 9, 1)) & (~psales["stockout"])]
            init_d = float(pre["quantity_sold"].tail(28).mean()) if len(pre) else 5.0
            on_hand = int(round(init_d * (lead_time + 5)))
            arrivals: dict[date, int] = {}
            on_order = 0

            hist_non_stockout: list[tuple[date, int]] = [
                (r.sale_date, int(r.quantity_sold))
                for r in pre.tail(60).itertuples()
            ]

            for d in sim_days:
                if d in arrivals:
                    qty_in = arrivals.pop(d)
                    on_hand += qty_in
                    on_order -= qty_in

                rec = by_date.get(d)
                demand = int(rec.latent_demand) if rec and rec.latent_demand is not None else int(rec.quantity_sold)
                sold = min(demand, on_hand)
                stockout_today = demand > on_hand
                on_hand -= sold

                total_sku_days += 1
                if stockout_today:
                    sim_stockouts += 1
                else:
                    hist_non_stockout.append((d, sold))
                    hist_non_stockout = hist_non_stockout[-60:]

                # Compute static ROP and target
                vals = [q for _, q in hist_non_stockout]
                cat_map = CATEGORY_FESTIVAL_PEAK.get(prod.category or "", {})
                factors = []
                for hd, _ in hist_non_stockout:
                    f_val = 1.0
                    for ev in festivals:
                        if ev.start_date <= hd <= ev.end_date:
                            peak = cat_map.get(ev.name, 1.5)
                            f_val = max(f_val, 1.0 + 0.5 * (peak - 1.0))
                    factors.append(f_val)

                d_est = calculate_defestivalized_mean(vals, factors)
                s_est = calculate_safety_stock_from_series(vals, lead_time_days=lead_time, review_period_days=1, z=1.65)
                rop = d_est * lead_time + s_est
                target = d_est * (lead_time + 1) + s_est

                # Check upcoming festival within lead_time + 14 days
                upcoming = [
                    ev for ev in festivals
                    if ev.end_date >= d and (ev.start_date - d).days <= (lead_time + 14)
                ]
                if upcoming:
                    ev = upcoming[0]
                    h = max(1, (ev.end_date - d).days)
                    cur_fc = sum(
                        fc_map.get((prod.id, d + timedelta(days=k)), d_est)
                        for k in range(h + 1)
                    )
                    s_fest = 1.65 * max(1.0, float(np.std(vals, ddof=1)) if len(vals) > 1 else d_est * 0.4) * math.sqrt(h)
                    target = max(target, cur_fc + s_fest)

                pos = on_hand + on_order
                if pos <= rop or (upcoming and pos < target):
                    rop_triggers += 1
                    q = apply_moq_pack(max(0.0, target - pos), prod.moq, prod.pack_size)
                    if q > 0:
                        arr_date = d + timedelta(days=lead_time)
                        arrivals[arr_date] = arrivals.get(arr_date, 0) + q
                        on_order += q

        sim_stockout_rate = sim_stockouts / max(1, total_sku_days)
        gen_baseline = 0.048
        diff_pp = (sim_stockout_rate - gen_baseline) * 100

        report = (
            f"# Censoring & Reorder Policy Sanity Check (Test Window: 2026-09-01 .. 2026-11-30)\n\n"
            f"- Store: Ghaziabad Central (60 SKUs x {len(sim_days)} days = {total_sku_days:,} SKU-days)\n"
            f"- Generator documented stockout rate: {gen_baseline:.2%}\n"
            f"- Test-window observed stockout rate in dataset: {actual_test_stockout_rate:.2%}\n"
            f"- Reorder engine simulated stockout rate: {sim_stockout_rate:.2%} ({sim_stockouts} stockout SKU-days)\n"
            f"- Reorder triggers across simulation: {rop_triggers:,}\n"
            f"- Delta vs generator baseline: {diff_pp:+.2f} percentage points\n"
            f"- Exit criterion (<= 8.00% stockouts): {'PASS' if sim_stockout_rate <= 0.08 else 'FAIL'}\n"
        )
        REPORT_PATH.write_text(report)
        print(report)
        assert sim_stockout_rate <= 0.08, f"Stockout rate {sim_stockout_rate:.2%} exceeds 8%!"
    finally:
        db.close()


if __name__ == "__main__":
    main()
