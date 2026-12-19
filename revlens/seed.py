from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np

from revlens.db import connect, init_db

REGIONS = ["North", "West", "South", "East", "Central"]
REGION_WT = [0.28, 0.27, 0.24, 0.12, 0.09]

CHANNELS = ["Direct Web", "Marketplace", "Mobile App", "B2B Wholesale"]
CHANNEL_WT = [0.34, 0.31, 0.23, 0.12]

CITY_TIERS = ["Tier 1", "Tier 2", "Tier 3"]
TIER_WT = [0.55, 0.30, 0.15]

CATALOG = {
    "Electronics": {
        "prefix": "EL",
        "price": (2499.0, 14999.0),
        "cogs": (0.58, 0.68),
        "elasticity": -1.65,
        "disc": 0.09,
        "items": [
            "ANC Wireless Earbuds", "Smart Fitness Band", "USB-C GaN Charger 65W",
            "Portable Bluetooth Speaker", "Mechanical Keyboard", "Ergonomic Wireless Mouse",
            "4K Webcam", "Power Bank 20000mAh", "Smart Desk Lamp",
            "Over-Ear ANC Headphones", "USB-C Multiport Dock", "Mesh Wi-Fi Router",
            "Portable SSD 1TB", "Smart Plug Pack", "Compact HD Projector",
        ],
    },
    "Home & Kitchen": {
        "prefix": "HK",
        "price": (899.0, 6499.0),
        "cogs": (0.46, 0.56),
        "elasticity": -1.10,
        "disc": 0.10,
        "items": [
            "Air Fryer 4.5L", "Steel Vacuum Flask", "Ceramic Cookware Set",
            "Cold Brew Maker", "Electric Kettle 1.8L", "Digital Kitchen Scale",
            "Cast Iron Skillet", "Bamboo Organiser Rack", "Desk HEPA Air Purifier",
            "Glass Lunch Box Set", "High-Speed Blender", "Ceramic Diffuser",
            "Grill Pan 28cm", "Filter Water Carafe", "Chef Knife Set",
        ],
    },
    "Personal Care": {
        "prefix": "PC",
        "price": (399.0, 1899.0),
        "cogs": (0.30, 0.40),
        "elasticity": -0.65,
        "disc": 0.07,
        "items": [
            "Vitamin C Serum", "SPF 50 Gel Sunscreen", "Niacinamide Moisturiser",
            "Scalp Care Shampoo", "Sonic Toothbrush", "Beard Grooming Kit",
            "Hyaluronic Night Cream", "Charcoal Clay Mask", "Aloe Body Lotion",
            "Lip Repair Balm", "Retinol Eye Gel", "Rosewater Mist",
            "Keratin Hair Mask", "Mineral Deodorant", "Micellar Cleanser",
        ],
    },
    "Athleisure": {
        "prefix": "AT",
        "price": (799.0, 4299.0),
        "cogs": (0.40, 0.50),
        "elasticity": -1.35,
        "disc": 0.12,
        "items": [
            "Dry-Fit Running Tee", "Compression Tights", "Lightweight Track Jacket",
            "Cushioned Running Shoes", "Seamless Yoga Leggings", "Training Shorts",
            "Breathable Gym Hoodie", "Grip Yoga Mat 6mm", "Performance Polo",
            "Ankle Socks Pack", "Gym Duffel 35L", "Windbreaker Jacket",
            "Cross-Training Sneakers", "Stretch Joggers", "UV Sports Cap",
        ],
    },
}

# Known late-2026 discount spikes used to validate rolling Z-score detection
ANOMALY_OVERRIDES = {
    ("2026-10", "SKU-AT-002"): 0.48,
    ("2026-11", "SKU-EL-001"): 0.44,
    ("2026-12", "SKU-HK-004"): 0.49,
    ("2026-12", "SKU-PC-003"): 0.46,
}


def _date_dimension(start: date, end: date) -> list[tuple[Any, ...]]:
    rows = []
    cur = start
    while cur <= end:
        rows.append((
            int(cur.strftime("%Y%m%d")),
            cur.isoformat(),
            cur.year,
            (cur.month - 1) // 3 + 1,
            cur.month,
            cur.strftime("%Y-%m"),
        ))
        cur += timedelta(days=1)
    return rows


def seed_database(db_path: Path | str | None = None, reset: bool = False) -> dict[str, Any]:
    init_db(db_path)

    with connect(db_path) as conn:
        existing = int(conn.execute("SELECT COUNT(*) AS n FROM fact_orders").fetchone()["n"])
        if existing > 0 and not reset:
            return {"seeded": False, "orders": existing}

        if reset:
            conn.executescript(
                "DELETE FROM fact_orders; DELETE FROM dim_campaigns; "
                "DELETE FROM dim_customers; DELETE FROM dim_products; "
                "DELETE FROM dim_date; DELETE FROM etl_audit_log;"
            )

        rng = np.random.default_rng(42)

        date_rows = _date_dimension(date(2025, 1, 1), date(2026, 12, 15))
        conn.executemany(
            "INSERT OR IGNORE INTO dim_date VALUES (?, ?, ?, ?, ?, ?)",
            date_rows,
        )

        month_dates: dict[str, list[date]] = {}
        for _, iso, _, _, _, m in date_rows:
            month_dates.setdefault(m, []).append(date.fromisoformat(iso))
        months = sorted(month_dates)

        prod_rows = []
        products = []
        pid = 1
        for cat, spec in CATALOG.items():
            for idx, name in enumerate(spec["items"], start=1):
                sku = f"SKU-{spec['prefix']}-{idx:03d}"
                price = round(float(rng.uniform(*spec["price"])), 0)
                cogs = round(price * float(rng.uniform(*spec["cogs"])), 2)
                prod_rows.append((pid, sku, name, cat, price, cogs))
                products.append({
                    "id": pid,
                    "sku": sku,
                    "price": price,
                    "cogs": cogs,
                    "elasticity": spec["elasticity"],
                    "disc": spec["disc"],
                })
                pid += 1

        conn.executemany(
            "INSERT INTO dim_products VALUES (?, ?, ?, ?, ?, ?)",
            prod_rows,
        )

        num_customers = 4500
        cohort_wt = np.linspace(0.75, 1.30, len(months))
        cohort_wt /= cohort_wt.sum()
        cohort_picks = rng.choice(len(months), size=num_customers, p=cohort_wt)

        cust_rows = []
        cohorts: dict[int, list[dict[str, Any]]] = {i: [] for i in range(len(months))}
        for cid in range(1, num_customers + 1):
            c_idx = int(cohort_picks[cid - 1])
            ds = month_dates[months[c_idx]]
            signup = ds[int(rng.integers(0, len(ds)))]
            ch = str(rng.choice(CHANNELS, p=CHANNEL_WT))
            reg = str(rng.choice(REGIONS, p=REGION_WT))
            tier = str(rng.choice(CITY_TIERS, p=TIER_WT))
            cust_rows.append((cid, signup.isoformat(), ch, reg, tier))
            cohorts[c_idx].append({"id": cid, "signup": signup, "channel": ch, "region": reg})

        conn.executemany(
            "INSERT INTO dim_customers VALUES (?, ?, ?, ?, ?)",
            cust_rows,
        )

        base_spend = {
            "Direct Web": 210000.0,
            "Marketplace": 265000.0,
            "Mobile App": 175000.0,
            "B2B Wholesale": 95000.0,
        }
        camp_rows = []
        for m_idx, m in enumerate(months):
            m_num = int(m.split("-")[1])
            festive = 1.35 if m_num in (10, 11) else (1.12 if m_num == 12 else 1.0)
            trend = 1.0 + 0.015 * m_idx
            for ch in CHANNELS:
                for reg, rw in zip(REGIONS, REGION_WT):
                    spend = round(base_spend[ch] * rw * festive * trend * float(rng.uniform(0.88, 1.14)), 2)
                    cpm = float(rng.uniform(140.0, 260.0))
                    impr = max(1000, int((spend / cpm) * 1000))
                    clicks = max(50, int(impr * float(rng.uniform(0.018, 0.042))))
                    camp_rows.append((m, ch, reg, spend, impr, clicks))

        conn.executemany(
            "INSERT INTO dim_campaigns (month_label, channel, region, spend_inr, impressions, clicks) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            camp_rows,
        )

        sku_disc: dict[tuple[int, str], float] = {}
        for p in products:
            for m in months:
                override = ANOMALY_OVERRIDES.get((m, p["sku"]))
                if override is not None:
                    d_val = override
                else:
                    m_num = int(m.split("-")[1])
                    bump = 0.05 if m_num in (10, 11) else 0.0
                    d_val = float(np.clip(p["disc"] + bump + rng.normal(0.0, 0.055), 0.0, 0.30))
                sku_disc[(p["id"], m)] = round(d_val, 4)

        ch_disc_bump = {"Direct Web": 0.0, "Marketplace": 0.02, "Mobile App": 0.01, "B2B Wholesale": 0.03}
        order_rows = []

        for m_idx, m in enumerate(months):
            ds = month_dates[m]
            m_num = int(m.split("-")[1])
            festive = 1.28 if m_num in (10, 11) else (1.10 if m_num == 12 else 1.0)

            active_pool = []
            for c_idx in range(m_idx + 1):
                age = m_idx - c_idx
                pool = cohorts[c_idx]
                if age == 0:
                    active_pool.extend(pool)
                else:
                    ret_prob = min(0.42, (0.12 + 0.25 * np.exp(-0.24 * age)) * festive)
                    keep = rng.random(len(pool)) < ret_prob
                    active_pool.extend(c for c, flag in zip(pool, keep) if flag)

            sku_wt = np.zeros(len(products), dtype=float)
            for i, p in enumerate(products):
                d_val = sku_disc[(p["id"], m)]
                ratio = (1.0 - d_val) / max(0.5, 1.0 - p["disc"])
                sku_wt[i] = (ratio ** p["elasticity"]) * float(rng.uniform(0.92, 1.08))
            sku_wt /= sku_wt.sum()

            order_probs = [0.32, 0.44, 0.24] if festive > 1.1 else [0.40, 0.40, 0.20]

            for c in active_pool:
                n_orders = int(rng.choice([1, 2, 3], p=order_probs))
                for _ in range(n_orders):
                    p = products[int(rng.choice(len(products), p=sku_wt))]
                    valid_ds = [d for d in ds if d >= c["signup"]]
                    odt = valid_ds[int(rng.integers(0, len(valid_ds)))] if valid_ds else c["signup"]
                    ch = c["channel"] if rng.random() < 0.80 else str(rng.choice(CHANNELS, p=CHANNEL_WT))
                    reg = c["region"]

                    base_d = sku_disc[(p["id"], m)]
                    if (m, p["sku"]) in ANOMALY_OVERRIDES:
                        disc_pct = round(float(np.clip(base_d + rng.normal(0.0, 0.015), 0.38, 0.60)), 4)
                    else:
                        disc_pct = round(
                            float(np.clip(base_d + ch_disc_bump[ch] + rng.normal(0.0, 0.012), 0.0, 0.35)),
                            4,
                        )

                    if ch == "B2B Wholesale":
                        qty = int(rng.integers(3, 10))
                    else:
                        qty = int(np.clip(rng.poisson(1.5), 1, 8))

                    gross = round(p["price"] * qty, 2)
                    disc_amt = round(gross * disc_pct, 2)
                    net = round(gross - disc_amt, 2)
                    cogs = round(p["cogs"] * qty, 2)
                    gp = round(net - cogs, 2)

                    order_rows.append((
                        odt.isoformat(),
                        int(odt.strftime("%Y%m%d")),
                        c["id"],
                        p["id"],
                        ch,
                        reg,
                        qty,
                        p["price"],
                        disc_pct,
                        gross,
                        disc_amt,
                        net,
                        cogs,
                        gp,
                    ))

        conn.executemany(
            "INSERT INTO fact_orders ("
            "order_date, date_key, customer_id, product_id, channel, region, "
            "quantity, unit_price, discount_pct, gross_revenue, discount_amount, "
            "net_revenue, total_cogs, gross_profit"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            order_rows,
        )

        conn.execute(
            "INSERT INTO etl_audit_log "
            "(run_timestamp, source_name, rows_received, rows_loaded, rows_rejected, status, notes) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                datetime.now(timezone.utc).isoformat(),
                "seed_24m",
                len(order_rows),
                len(order_rows),
                0,
                "SUCCESS",
                f"loaded {len(prod_rows)} skus, {len(cust_rows)} customers, {len(order_rows)} orders",
            ),
        )

        return {
            "seeded": True,
            "products": len(prod_rows),
            "customers": len(cust_rows),
            "campaigns": len(camp_rows),
            "orders": len(order_rows),
        }


if __name__ == "__main__":
    print(seed_database(reset=True))