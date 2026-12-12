# Censoring & Reorder Policy Sanity Check (Test Window: 2026-09-01 .. 2026-11-30)

- Store: Ghaziabad Central (60 SKUs x 91 days = 5,460 SKU-days)
- Generator documented stockout rate: 4.80%
- Test-window observed stockout rate in dataset: 4.14%
- Reorder engine simulated stockout rate: 0.38% (21 stockout SKU-days)
- Reorder triggers across simulation: 1,239
- Delta vs generator baseline: -4.42 percentage points
- Exit criterion (<= 8.00% stockouts): PASS
