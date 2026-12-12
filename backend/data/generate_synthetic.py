"""
Synthetic kirana dataset generator, v2.

Simulates 4 stores x 60 SKUs x 2021-01-01 .. 2026-11-30 (daily), with:
  * Indian festival demand effects (Diwali, Holi, Dussehra, Raksha Bandhan, Eid)
  * promotions, weekly / monthly seasonality, a mild growth trend
  * a stock-constrained sales process: units_sold = min(latent demand, stock on hand),
    so stockouts censor sales exactly like in a real shop
  * supplier lead times with variability, MOQ / pack sizes
  * a manager ordering policy that uses ONLY past data (no peeking at future demand)

IMPORTANT: everything is synthetic. Festival multipliers and all other parameters are
ASSUMPTIONS (dumped to generator_assumptions.json), not measured values. Say so in the viva.

Outputs (default: ./raw/ next to this file):
  stores.csv, suppliers.csv, products.csv, festivals.csv,
  daily_sales.parquet, purchase_orders.parquet, decisions.parquet,
  generator_assumptions.json

Column rules:
  days_to_next_festival is capped at 60 (next_festival = 'None' beyond that).
  latent_demand  -> evaluation only. NEVER use it as a model feature or training target for
                    the production pipeline. Train on units_sold (what a real shop observes)
                    and handle stockout days (stockout == True) as censored.
  split          -> 'warmup' (first 28 days), 'train', or 'test' (2026-09-01 onwards,
                    contains Diwali 2026).

Run:  python generate_synthetic.py [--out DIR] [--seed N]
"""
from __future__ import annotations

import argparse
import json
import uuid
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

START = date(2021, 1, 1)
END = date(2026, 11, 30)
TEST_START = date(2026, 9, 1)
WARMUP_DAYS = 28
NS = uuid.UUID("6f1c2b7e-3f5a-4c1d-9a55-0d6b0f2a1e10")  # fixed -> reproducible ids


def _id(kind: str, key: str) -> str:
    return str(uuid.uuid5(NS, f"{kind}:{key}"))


# --------------------------------------------------------------------------- #
# Master data
# --------------------------------------------------------------------------- #
# name, city, demand scale, festive sensitivity (scales the festival uplift)
STORES = [
    ("Ghaziabad Central", "Ghaziabad", 1.00, 1.00),
    ("Indirapuram",       "Ghaziabad", 1.35, 1.10),
    ("Noida Sector 18",   "Noida",     1.15, 1.20),
    ("Vaishali",          "Ghaziabad", 0.70, 0.85),
]

# name: (nominal lead time days, lead-time sd, credit terms days)
SUPPLIERS = {
    "Sharma Traders":       (5, 1.0, 15),
    "Gupta Wholesale":      (4, 1.0, 21),
    "Delhi Dairy Co":       (2, 0.5, 7),
    "Festive Mart":         (6, 1.5, 15),
    "SnackCo Distributors": (3, 1.0, 21),
    "CoolDrinks Agency":    (3, 1.0, 10),
}
CATEGORY_SUPPLIER = {
    "Dry Fruits": "Sharma Traders", "Sweets": "Sharma Traders",
    "Dairy": "Delhi Dairy Co", "FestivalDecor": "Festive Mart",
    "Staples": "Gupta Wholesale", "Snacks": "SnackCo Distributors",
    "Beverages": "CoolDrinks Agency",
}
CAT_PACK = {"Dry Fruits": 6, "Sweets": 6, "Dairy": 12, "FestivalDecor": 6,
            "Staples": 6, "Snacks": 12, "Beverages": 12}
CATS = list(CAT_PACK)

# name, cost, sell price, base daily demand for a store with scale 1.0 (generator-internal)
SKUS = {
    "Dry Fruits": [
        ("Kaju 500g", 350, 450, 5.0), ("Almond 500g", 400, 520, 5.0),
        ("Pistachio 250g", 500, 680, 2.5), ("Walnut 500g", 420, 540, 3.0),
        ("Raisin 500g", 160, 210, 4.0), ("Anjeer 250g", 300, 400, 1.5),
        ("Dates 500g", 150, 200, 4.0), ("Makhana 250g", 220, 300, 3.0)],
    "Sweets": [
        ("Soan Papdi 500g", 90, 140, 4.0), ("Gulab Jamun Mix 200g", 60, 95, 5.0),
        ("Rasgulla Tin 1kg", 180, 260, 3.0), ("Kaju Katli 500g", 380, 500, 3.0),
        ("Besan Ladoo 500g", 200, 280, 3.0), ("Jalebi Mix 200g", 50, 80, 3.0),
        ("Chocolate Gift Box 200g", 150, 220, 2.5), ("Gajak 400g", 120, 170, 2.0)],
    "Dairy": [
        ("Ghee 1L", 400, 500, 4.0), ("Ghee 500ml", 220, 280, 5.0),
        ("Paneer 200g", 80, 110, 7.0), ("Milk 1L", 55, 68, 20.0),
        ("Curd 400g", 35, 45, 12.0), ("Butter 500g", 250, 300, 5.0),
        ("Cheese Slices 200g", 120, 150, 4.0), ("Khoya 250g", 140, 190, 1.5)],
    "FestivalDecor": [
        ("Diya Pack (12)", 40, 60, 2.0), ("Rangoli Colors", 50, 80, 1.5),
        ("Fairy Lights 5m", 120, 180, 1.5), ("Puja Thali Set", 150, 250, 1.0),
        ("Incense Sticks", 30, 50, 4.0), ("Candle Pack (6)", 60, 90, 2.5)],
    "Staples": [
        ("Rice 5kg", 280, 340, 8.0), ("Atta 5kg", 220, 270, 10.0),
        ("Sugar 1kg", 40, 52, 12.0), ("Sunflower Oil 1L", 130, 165, 8.0),
        ("Toor Dal 1kg", 120, 150, 6.0), ("Moong Dal 1kg", 110, 140, 4.0),
        ("Chana Dal 1kg", 90, 115, 4.0), ("Salt 1kg", 18, 24, 8.0),
        ("Mustard Oil 1L", 150, 185, 4.0), ("Besan 1kg", 70, 90, 3.0),
        ("Poha 500g", 30, 40, 4.0), ("Tea 500g", 180, 230, 6.0)],
    "Snacks": [
        ("Namkeen 400g", 70, 95, 8.0), ("Biscuits Family Pack", 45, 60, 14.0),
        ("Chips Party Pack", 60, 85, 10.0), ("Popcorn 100g", 25, 35, 3.0),
        ("Bhujia 400g", 75, 100, 6.0), ("Cookies 300g", 55, 75, 5.0),
        ("Chocolate Multipack", 90, 125, 4.0), ("Instant Noodles 5-pack", 60, 75, 10.0),
        ("Papad 200g", 35, 48, 4.0)],
    "Beverages": [
        ("Cola 2L", 75, 95, 9.0), ("Mango Drink 1L", 45, 60, 7.0),
        ("Fruit Juice 1L", 70, 95, 5.0), ("Soda 750ml", 20, 30, 6.0),
        ("Coffee 200g", 220, 290, 3.0), ("Cold Drink 6-pack", 180, 230, 3.0),
        ("Energy Drink", 90, 125, 2.0), ("Drinking Water 20L", 45, 70, 4.0),
        ("Lassi 200ml", 15, 22, 8.0)],
}

# Negative-binomial overdispersion (variance = mu + alpha * mu^2)
ALPHA = {"Dry Fruits": 0.10, "Sweets": 0.15, "Dairy": 0.06, "FestivalDecor": 0.20,
         "Staples": 0.04, "Snacks": 0.08, "Beverages": 0.08}

_FLAT = [1.0] * 12
MONTH_FACTOR = {c: list(_FLAT) for c in CATS}
MONTH_FACTOR["Beverages"] = [0.80, 0.85, 1.15, 1.35, 1.35, 1.30, 1.15, 1.05, 1.00, 0.95, 0.85, 0.80]
MONTH_FACTOR["Dry Fruits"] = [1.15, 1.10, 1.00, 0.90, 0.90, 0.90, 0.90, 0.95, 1.00, 1.05, 1.15, 1.15]
WEEKLY = np.array([0.95, 0.90, 0.85, 0.95, 1.10, 1.30, 1.15])  # Mon..Sun
ANNUAL_GROWTH = 0.05

# --------------------------------------------------------------------------- #
# Festivals (ASSUMPTIONS)
# --------------------------------------------------------------------------- #
# Dates for Diwali, Holi, Dussehra and Eid were cross-checked against the Python
# `holidays` package (India). Raksha Bandhan is not in that package: verify it yourself.
FEST_DATES = {
    "Diwali":        ["2021-11-04", "2022-10-24", "2023-11-12", "2024-10-31", "2025-10-20", "2026-11-08"],
    "Holi":          ["2021-03-29", "2022-03-18", "2023-03-08", "2024-03-25", "2025-03-14", "2026-03-04"],
    "Dussehra":      ["2021-10-15", "2022-10-05", "2023-10-24", "2024-10-12", "2025-10-02", "2026-10-20"],
    "RakshaBandhan": ["2021-08-22", "2022-08-11", "2023-08-30", "2024-08-19", "2025-08-09", "2026-08-28"],
    "Eid":           ["2021-05-14", "2022-05-03", "2023-04-22", "2024-04-11", "2025-03-31", "2026-03-21"],
}
# (days of ramp-up before the festival, demand-peak offset in days (negative = before the
#  festival day), days of decay after, multiplier on the festival day itself)
FEST_TIMING = {
    "Diwali":        (12, -2, 3, 0.6),
    "Holi":          (7, -1, 2, 1.0),
    "Dussehra":      (5, -1, 2, 1.0),
    "RakshaBandhan": (6, -1, 1, 1.0),
    "Eid":           (5, -1, 2, 1.0),
}
# Peak demand as a multiple of normal demand, per category and festival.
FEST_MULT = {
    #                 Diwali Holi Dussehra Raksha Eid
    "Dry Fruits":    [3.0, 1.2, 1.3, 1.8, 1.6],
    "Sweets":        [2.8, 2.0, 1.5, 2.5, 1.8],
    "Dairy":         [1.6, 1.5, 1.2, 1.4, 1.5],
    "FestivalDecor": [4.0, 1.1, 1.8, 1.2, 1.1],
    "Staples":       [1.25, 1.1, 1.1, 1.05, 1.2],
    "Snacks":        [2.0, 2.0, 1.3, 1.4, 1.4],
    "Beverages":     [1.6, 1.9, 1.2, 1.2, 1.3],
}
FEST_ORDER = ["Diwali", "Holi", "Dussehra", "RakshaBandhan", "Eid"]

# Promotions
PROMO_START_PROB = 0.016      # per day -> ~8% of days covered (blocks of 3-7 days)
PROMO_LIFT = (1.15, 1.25)
PROMO_DISCOUNT = (0.05, 0.15)

# Manager ordering policy (uses only past data)
REVIEW_DAYS = 7
TRAILING = 28
Z_SERVICE = 1.2
MANAGER_KNOWS_FESTIVAL_FRACTION = 0.4   # manager anticipates 40% of the true uplift
MANAGER_NOISE_SD = 0.15
MANAGER_SKIP_PROB = 0.05
PANIC_COVER_DAYS = 2
PANIC_FACTOR = 1.5
LEAD_DELAY_PROB = 0.08
LABEL_HORIZON = 30
STOCKOUT_LOSS_SHARE = 0.05    # stockout_next_30d: lost units >= 5% of the next-30-day demand
OVERSTOCK_COVER_DAYS = 15     # overstock_next_30d: still > 15 days of cover left at day 30
NEXT_FESTIVAL_CAP = 60        # days_to_next_festival is capped; beyond that next_festival = 'None'


def festival_shape(pre: int, peak: int, post: int, dayof: float):
    r = np.arange(-pre, post + 1)
    shape = np.where(r <= peak,
                     (r + pre + 1) / (peak + pre + 1),
                     1.0 - (r - peak) / (post - peak + 1))
    shape = shape.astype(float)
    shape[r == 0] *= dayof
    return r, shape


def build_master():
    stores = pd.DataFrame([{"id": _id("store", n), "name": n, "city": c}
                           for n, c, _, _ in STORES])
    suppliers = pd.DataFrame([{
        "id": _id("supplier", n), "name": n,
        "email": f"{n.lower().replace(' ', '.')}@example.com",
        "contact_number": f"98000000{i:02d}",
        "lead_time_days": v[0], "credit_terms_days": v[2],
    } for i, (n, v) in enumerate(SUPPLIERS.items())])
    sup_id = dict(zip(suppliers["name"], suppliers["id"]))
    rows = []
    n = 0
    for cat in CATS:
        for name, cost, sell, base in SKUS[cat]:
            n += 1
            pack = CAT_PACK[cat]
            rows.append({"id": _id("product", f"P{n:03d}"), "sku": f"P{n:03d}", "name": name,
                         "category": cat, "cost_price": cost, "selling_price": sell,
                         "supplier_id": sup_id[CATEGORY_SUPPLIER[cat]],
                         "moq": 2 * pack, "pack_size": pack, "_base": base})
    products = pd.DataFrame(rows)
    return stores, suppliers, products


def build_festivals() -> pd.DataFrame:
    rows = []
    for name in FEST_ORDER:
        pre, _, post, _ = FEST_TIMING[name]
        for d in FEST_DATES[name]:
            f = pd.Timestamp(d).date()
            rows.append({"id": _id("festival", f"{name}:{d}"), "name": name, "year": f.year,
                         "festival_date": f, "start_date": f - timedelta(days=pre),
                         "end_date": f + timedelta(days=post)})
    return pd.DataFrame(rows).sort_values("festival_date").reset_index(drop=True)


def simulate(seed: int):
    rng = np.random.default_rng(seed)
    stores, suppliers, products = build_master()
    festivals = build_festivals()

    dates = pd.date_range(START, END, freq="D")
    D = len(dates)
    dow = dates.dayofweek.to_numpy()
    month0 = dates.month.to_numpy() - 1

    # ---- series = (store, sku) ------------------------------------------------
    n_st, n_sk = len(stores), len(products)
    S = n_st * n_sk
    st_idx = np.repeat(np.arange(n_st), n_sk)
    sk_idx = np.tile(np.arange(n_sk), n_st)
    cat_idx = np.array([CATS.index(c) for c in products["category"]])[sk_idx]
    store_scale = np.array([s[2] for s in STORES])[st_idx]
    store_sens = np.array([s[3] for s in STORES])[st_idx]
    base = (products["_base"].to_numpy()[sk_idx] * store_scale
            * rng.lognormal(0.0, 0.10, S))
    pack = products["pack_size"].to_numpy()[sk_idx]
    moq = products["moq"].to_numpy()[sk_idx]
    sup_name = np.array([CATEGORY_SUPPLIER[c] for c in products["category"]])[sk_idx]
    lead_base = np.array([SUPPLIERS[s][0] for s in sup_name])
    lead_sd = np.array([SUPPLIERS[s][1] for s in sup_name])
    alpha = np.array([ALPHA[c] for c in CATS])[cat_idx]

    # ---- festival factors: true (with noise, store sensitivity) and manager-known ----
    factor_true = np.ones((S, D))
    factor_det = np.ones((len(CATS), D))
    for _, ev in festivals.iterrows():
        pre, peak, post, dayof = FEST_TIMING[ev["name"]]
        r, shape = festival_shape(pre, peak, post, dayof)
        day0 = (ev["festival_date"] - START).days
        idx = day0 + r
        ok = (idx >= 0) & (idx < D)
        idx, shp = idx[ok], shape[ok]
        m_cat = np.array([FEST_MULT[c][FEST_ORDER.index(ev["name"])] for c in CATS])
        cat_noise = rng.lognormal(0.0, 0.06, len(CATS))
        ser_noise = rng.lognormal(0.0, 0.10, S)
        uplift = (m_cat[cat_idx] - 1.0) * store_sens * cat_noise[cat_idx] * ser_noise
        factor_true[:, idx] = np.maximum(factor_true[:, idx], 1.0 + uplift[:, None] * shp[None, :])
        factor_det[:, idx] = np.maximum(factor_det[:, idx],
                                        1.0 + (m_cat - 1.0)[:, None] * shp[None, :])
    f_known_cat = 1.0 + MANAGER_KNOWS_FESTIVAL_FRACTION * (factor_det - 1.0)
    f_known = f_known_cat[cat_idx]                                 # (S, D)
    pad = 40
    f_known_pad = np.concatenate([f_known, np.ones((S, pad))], axis=1)
    Fcum = np.concatenate([np.zeros((S, 1)), np.cumsum(f_known_pad, axis=1)], axis=1)

    # ---- promotions ----------------------------------------------------------
    promo = np.zeros((S, D), dtype=bool)
    lift = np.ones((S, D))
    disc = np.zeros((S, D))
    remaining = np.zeros(S, dtype=int)
    cur_lift = np.ones(S)
    cur_disc = np.zeros(S)
    for t in range(D):
        start = (rng.random(S) < PROMO_START_PROB) & (remaining == 0)
        remaining[start] = rng.integers(3, 8, start.sum())
        cur_lift[start] = rng.uniform(*PROMO_LIFT, start.sum())
        cur_disc[start] = rng.uniform(*PROMO_DISCOUNT, start.sum())
        on = remaining > 0
        promo[on, t] = True
        lift[on, t] = cur_lift[on]
        disc[on, t] = cur_disc[on]
        remaining[on] -= 1

    # ---- latent demand -------------------------------------------------------
    month_arr = np.array([MONTH_FACTOR[c] for c in CATS])          # (7, 12)
    trend = (1.0 + ANNUAL_GROWTH) ** (np.arange(D) / 365.0)
    mu = (base[:, None] * WEEKLY[dow][None, :] * month_arr[cat_idx][:, month0]
          * trend[None, :] * factor_true * lift)
    mu = np.maximum(mu, 1e-6)
    r_nb = 1.0 / alpha[:, None]
    p_nb = r_nb / (r_nb + mu)
    demand = rng.negative_binomial(r_nb, p_nb)

    # ---- stock-constrained simulation + manager policy -------------------------
    review_dow = (np.arange(S) * 3) % 7
    on_hand = np.ceil(10 * base)
    on_order = np.zeros(S)
    incoming = np.zeros((S, D + 60))
    sold_a = np.zeros((S, D))
    lost_a = np.zeros((S, D))
    oh_a = np.zeros((S, D))
    oo_a = np.zeros((S, D))
    cs1 = np.zeros((S, D + 1))   # sum of sales on in-stock days
    cs2 = np.zeros((S, D + 1))   # sum of squared sales on in-stock days
    cn = np.zeros((S, D + 1))    # count of in-stock days
    est_prev = base.copy()       # manager's last demand estimate (initial = his experience)
    dec_rows, po_rows = [], []

    for t in range(D):
        arr = incoming[:, t]
        on_hand = on_hand + arr
        on_order = on_order - arr
        dem = demand[:, t].astype(float)
        sold = np.minimum(dem, on_hand)
        on_hand = on_hand - sold
        sold_a[:, t], lost_a[:, t], oh_a[:, t] = sold, dem - sold, on_hand
        ok = (dem - sold) == 0       # shop never ran out today -> sales are an uncensored signal
        cs1[:, t + 1] = cs1[:, t] + np.where(ok, sold, 0.0)
        cs2[:, t + 1] = cs2[:, t] + np.where(ok, sold * sold, 0.0)
        cn[:, t + 1] = cn[:, t] + ok

        idx = np.nonzero(review_dow == dow[t])[0]
        if len(idx):
            n = min(TRAILING, t + 1)
            # The manager knows which days he was out of stock and ignores them when
            # estimating demand (otherwise a stockout makes him under-order again).
            cnt = cn[idx, t + 1] - cn[idx, t + 1 - n]
            safe = np.maximum(cnt, 1.0)
            mean = (cs1[idx, t + 1] - cs1[idx, t + 1 - n]) / safe
            var = (cs2[idx, t + 1] - cs2[idx, t + 1 - n]) / safe - mean ** 2
            f_past = (Fcum[idx, t + 1] - Fcum[idx, t + 1 - n]) / n
            enough = cnt >= 5
            est = np.where(enough, mean / np.maximum(f_past, 1.0), est_prev[idx])  # de-festivalised level
            est = np.maximum(est, 0.1)
            est_prev[idx] = est
            sd = np.where(enough, np.sqrt(np.maximum(var, 0.0)), 0.5 * est)
            H = lead_base[idx] + REVIEW_DAYS
            f_fut = (Fcum[idx, t + 1 + H] - Fcum[idx, t + 1]) / H
            S_level = est * f_fut * H + Z_SERVICE * sd * np.sqrt(H)
            position = on_hand[idx] + on_order[idx]
            raw = S_level - position
            # periodic-review order-up-to policy: top up to S at every weekly review
            # (skip only when the top-up would be less than half a minimum order)
            need = raw >= 0.5 * moq[idx]
            formula = np.where(need, np.maximum(moq[idx], np.ceil(raw / pack[idx]) * pack[idx]), 0.0)

            noise = rng.lognormal(0.0, MANAGER_NOISE_SD, len(idx))
            ordered = np.where(formula > 0,
                               np.maximum(moq[idx], np.ceil(formula * noise / pack[idx]) * pack[idx]), 0.0)
            skip = rng.random(len(idx)) < MANAGER_SKIP_PROB
            ordered = np.where(skip, 0.0, ordered)
            panic = (formula > 0) & (on_hand[idx] < PANIC_COVER_DAYS * est)
            ordered = np.where(panic & (ordered > 0),
                               np.ceil(ordered * PANIC_FACTOR / pack[idx]) * pack[idx], ordered)

            placed = ordered > 0
            if placed.any():
                ii = idx[placed]
                lead = lead_base[ii] + np.rint(rng.normal(0, lead_sd[ii])).astype(int)
                lead = lead + np.where(rng.random(len(ii)) < LEAD_DELAY_PROB,
                                       rng.integers(2, 5, len(ii)), 0)
                lead = np.maximum(lead, 1)
                arrival = t + lead
                np.add.at(incoming, (ii, arrival), ordered[placed])
                on_order[ii] += ordered[placed]
                po_rows.append(pd.DataFrame({
                    "s": ii, "order_t": t, "qty": ordered[placed].astype(int),
                    "promised_lead_days": lead_base[ii], "actual_lead_days": lead,
                    "arrival_t": arrival}))
            dec_rows.append(pd.DataFrame({
                "s": idx, "t": t, "on_hand": on_hand[idx], "on_order_before": position - on_hand[idx],
                "est_daily_demand": est, "est_daily_sd": sd,
                "cover_days": on_hand[idx] / est, "known_festival_factor": f_fut,
                "formula_qty": formula.astype(int), "ordered_qty": ordered.astype(int)}))
        oo_a[:, t] = on_order

    # ---- assemble daily_sales ---------------------------------------------------
    fest_dates_sorted = np.array(sorted(pd.to_datetime(festivals["festival_date"]).values))
    fest_names_sorted = festivals.sort_values("festival_date")["name"].to_numpy()
    pos = np.searchsorted(fest_dates_sorted, dates.values, side="left")
    has_next = pos < len(fest_dates_sorted)
    next_dates = fest_dates_sorted[np.minimum(pos, len(fest_dates_sorted) - 1)]
    days_to_next = np.where(has_next, (next_dates - dates.values).astype("timedelta64[D]").astype(int), 10 ** 6)
    next_name = np.where(has_next, fest_names_sorted[np.minimum(pos, len(fest_dates_sorted) - 1)], "None")
    beyond = days_to_next > NEXT_FESTIVAL_CAP
    days_to_next = np.minimum(days_to_next, NEXT_FESTIVAL_CAP)
    next_name = np.where(beyond, "None", next_name)
    fest_name = np.full(D, "None", dtype=object)
    best = np.full(D, 10 ** 6)
    for _, ev in festivals.iterrows():
        pre, _, post, _ = FEST_TIMING[ev["name"]]
        day0 = (ev["festival_date"] - START).days
        for r in range(-pre, post + 1):
            i = day0 + r
            if 0 <= i < D and abs(r) < best[i]:
                best[i] = abs(r)
                fest_name[i] = ev["name"]
    split = np.where(np.arange(D) < WARMUP_DAYS, "warmup",
                     np.where(dates.date >= TEST_START, "test", "train"))

    def tile(a):
        return np.tile(a, S)

    price = products["selling_price"].to_numpy()[sk_idx][:, None] * (1.0 - disc)
    sales = pd.DataFrame({
        "store_id": np.repeat(stores["id"].to_numpy()[st_idx], D),
        "sku": np.repeat(products["sku"].to_numpy()[sk_idx], D),
        "date": tile(dates.values),
        "latent_demand": demand.ravel().astype(int),
        "units_sold": sold_a.ravel().astype(int),
        "lost_sales": lost_a.ravel().astype(int),
        "stock_on_hand": oh_a.ravel().astype(int),
        "on_order": oo_a.ravel().astype(int),
        "stockout": (lost_a > 0).ravel(),
        "selling_price": np.round(price, 2).ravel(),
        "promotion": promo.ravel(),
        "discount_pct": np.round(disc * 100, 1).ravel(),
        "festival_name": tile(fest_name),
        "is_festival_window": tile(fest_name != "None"),
        "next_festival": tile(next_name),
        "days_to_next_festival": tile(days_to_next),
        "split": tile(split),
    })

    # ---- purchase orders -------------------------------------------------------
    po = pd.concat(po_rows, ignore_index=True)
    po_df = pd.DataFrame({
        "store_id": stores["id"].to_numpy()[st_idx[po["s"]]],
        "sku": products["sku"].to_numpy()[sk_idx[po["s"]]],
        "supplier_id": products["supplier_id"].to_numpy()[sk_idx[po["s"]]],
        "order_date": dates.values[po["order_t"]],
        "qty": po["qty"].to_numpy(),
        "promised_lead_days": po["promised_lead_days"].to_numpy(),
        "actual_lead_days": po["actual_lead_days"].to_numpy(),
        "arrival_date": dates.values[np.minimum(po["arrival_t"].to_numpy(), D - 1)],
        "arrived_within_data": po["arrival_t"].to_numpy() < D,
    })

    # ---- decisions (labels use the realised trajectory) ----------------------------
    dec = pd.concat(dec_rows, ignore_index=True)
    s, t = dec["s"].to_numpy(), dec["t"].to_numpy()
    cum = lambda a: np.concatenate([np.zeros((S, 1)), np.cumsum(a, axis=1)], axis=1)
    c_dem, c_sold, c_lost = cum(demand), cum(sold_a), cum(lost_a)
    full = t + LABEL_HORIZON < D
    dec = dec[full].copy(); s, t = s[full], t[full]
    h = LABEL_HORIZON
    dec["actual_demand_30d"] = (c_dem[s, t + 1 + h] - c_dem[s, t + 1]).astype(int)
    dec["units_sold_30d"] = (c_sold[s, t + 1 + h] - c_sold[s, t + 1]).astype(int)
    dec["lost_units_30d"] = (c_lost[s, t + 1 + h] - c_lost[s, t + 1]).astype(int)
    dec["stockout_next_30d"] = (dec["lost_units_30d"].to_numpy()
                                >= STOCKOUT_LOSS_SHARE * np.maximum(dec["actual_demand_30d"].to_numpy(), 1))
    dec["overstock_next_30d"] = (oh_a[s, t + h]
                                 > OVERSTOCK_COVER_DAYS * dec["units_sold_30d"].to_numpy() / LABEL_HORIZON)
    dec.insert(0, "store_id", stores["id"].to_numpy()[st_idx[s]])
    dec.insert(1, "sku", products["sku"].to_numpy()[sk_idx[s]])
    dec.insert(2, "decision_date", dates.values[t])
    dec["days_to_next_festival"] = days_to_next[t]
    dec["next_festival"] = next_name[t]
    dec["lead_time_days"] = lead_base[s]
    dec = dec.drop(columns=["s", "t"]).reset_index(drop=True)
    for c in ("on_hand", "on_order_before"):
        dec[c] = dec[c].round().astype(int)
    for c in ("est_daily_demand", "est_daily_sd", "cover_days", "known_festival_factor"):
        dec[c] = dec[c].round(3)

    return stores, suppliers, products.drop(columns=["_base"]), festivals, sales, po_df, dec


def assumptions(seed: int) -> dict:
    return {
        "note": "ALL values are assumptions for a synthetic dataset, not measured data.",
        "seed": seed, "start": str(START), "end": str(END), "test_start": str(TEST_START),
        "warmup_days": WARMUP_DAYS, "stores": len(STORES), "skus": sum(len(v) for v in SKUS.values()),
        "festival_dates": FEST_DATES,
        "festival_timing(pre_days,peak_offset,post_days,festival_day_factor)": FEST_TIMING,
        "festival_peak_multiplier[Diwali,Holi,Dussehra,RakshaBandhan,Eid]": FEST_MULT,
        "per_event_noise": {"category_lognormal_sd": 0.06, "series_lognormal_sd": 0.10},
        "weekly_multiplier_mon_to_sun": WEEKLY.tolist(), "annual_growth": ANNUAL_GROWTH,
        "month_factor_overrides": {k: v for k, v in MONTH_FACTOR.items() if v != _FLAT},
        "negative_binomial_alpha": ALPHA,
        "promotions": {"start_prob_per_day": PROMO_START_PROB, "block_days": [3, 7],
                       "lift": PROMO_LIFT, "discount": PROMO_DISCOUNT},
        "manager_policy": {
            "review_every_days": REVIEW_DAYS, "trailing_days": TRAILING, "z": Z_SERVICE,
            "known_festival_fraction": MANAGER_KNOWS_FESTIVAL_FRACTION,
            "order_noise_lognormal_sd": MANAGER_NOISE_SD, "skip_prob": MANAGER_SKIP_PROB,
            "panic_if_cover_days_below": PANIC_COVER_DAYS, "panic_factor": PANIC_FACTOR,
            "uses_future_demand": False},
        "lead_time": {"delay_prob": LEAD_DELAY_PROB, "delay_days": [2, 4]},
        "decision_labels": {"stockout_next_30d": f"lost units >= {STOCKOUT_LOSS_SHARE:.0%} of next-30-day demand",
                            "overstock_next_30d": f"> {OVERSTOCK_COVER_DAYS} days of cover left 30 days later"},
    }


def report(sales: pd.DataFrame, dec: pd.DataFrame, po: pd.DataFrame, products: pd.DataFrame):
    print(f"daily_sales:     {len(sales):>9,} rows  ({sales['date'].min().date()} .. {sales['date'].max().date()})")
    print(f"decisions:       {len(dec):>9,} rows")
    print(f"purchase_orders: {len(po):>9,} rows")
    tr = sales[sales["split"] != "warmup"]
    print(f"overall fill rate (units_sold / latent_demand): {tr.units_sold.sum() / tr.latent_demand.sum():.3f}")
    print(f"stockout-day share: {tr.stockout.mean():.3f}")
    fw = tr[tr.is_festival_window]
    print(f"fill rate inside festival windows: {fw.units_sold.sum() / fw.latent_demand.sum():.3f}"
          f"  | outside: {tr[~tr.is_festival_window].units_sold.sum() / tr[~tr.is_festival_window].latent_demand.sum():.3f}")
    cat = sales.merge(products[["sku", "category"]], on="sku")
    d = cat[(cat.date >= "2025-10-08") & (cat.date <= "2025-10-24")]
    base = cat[(cat.date >= "2025-09-01") & (cat.date <= "2025-09-30")].groupby("category").latent_demand.mean()
    peak = d.groupby("category").latent_demand.max()
    print("latent demand, Diwali 2025 window peak-day mean vs Sep-2025 mean:")
    daily = d.groupby(["category", "date"]).latent_demand.mean().groupby("category").max()
    print((daily / base).round(2).to_string())
    print(f"decision labels: stockout_next_30d={dec.stockout_next_30d.mean():.3f}, "
          f"overstock_next_30d={dec.overstock_next_30d.mean():.3f}, "
          f"manager/formula ratio (when ordered)={(dec.ordered_qty[dec.formula_qty > 0] / dec.formula_qty[dec.formula_qty > 0]).mean():.3f}")
    print(f"actual lead time mean {po.actual_lead_days.mean():.2f} vs promised {po.promised_lead_days.mean():.2f}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent / "raw"))
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    stores, suppliers, products, festivals, sales, po, dec = simulate(a.seed)
    stores.to_csv(out / "stores.csv", index=False)
    suppliers.to_csv(out / "suppliers.csv", index=False)
    products.to_csv(out / "products.csv", index=False)
    festivals.to_csv(out / "festivals.csv", index=False)
    sales.to_parquet(out / "daily_sales.parquet", index=False)
    po.to_parquet(out / "purchase_orders.parquet", index=False)
    dec.to_parquet(out / "decisions.parquet", index=False)
    (out / "generator_assumptions.json").write_text(json.dumps(assumptions(a.seed), indent=2, default=str))
    report(sales, dec, po, products)
    print(f"written to {out}")


if __name__ == "__main__":
    main()