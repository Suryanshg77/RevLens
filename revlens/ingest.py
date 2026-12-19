from __future__ import annotations

import io
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from revlens.db import connect, init_db

REQUIRED_COLS = {
    "order_date",
    "customer_id",
    "sku_code",
    "channel",
    "region",
    "quantity",
    "unit_price",
    "discount_pct",
}
CHANNELS = {"Direct Web", "Marketplace", "Mobile App", "B2B Wholesale"}
REGIONS = {"North", "West", "South", "East", "Central"}


def ingest_orders_csv(
    csv_bytes: bytes,
    source_name: str = "upload.csv",
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    init_db(db_path)

    try:
        df = pd.read_csv(io.BytesIO(csv_bytes))
    except Exception as exc:
        raise ValueError(f"Invalid CSV file: {exc}") from exc

    missing = REQUIRED_COLS - set(df.columns)
    if missing:
        raise ValueError(f"Missing required columns: {', '.join(sorted(missing))}")
    if df.empty:
        raise ValueError("CSV contains no rows.")

    errors: list[str] = []
    valid_rows: list[tuple[Any, ...]] = []
    extra_dates: dict[int, tuple[Any, ...]] = {}

    with connect(db_path) as conn:
        cust_ids = {int(r["customer_id"]) for r in conn.execute("SELECT customer_id FROM dim_customers")}
        sku_lookup = {
            str(r["sku_code"]): (int(r["product_id"]), float(r["unit_cogs"]))
            for r in conn.execute("SELECT product_id, sku_code, unit_cogs FROM dim_products")
        }

        for idx, row in df.iterrows():
            line = int(idx) + 2
            try:
                odt = date.fromisoformat(str(row["order_date"]).strip()[:10])
            except Exception:
                errors.append(f"row {line}: bad order_date")
                continue

            try:
                cid = int(row["customer_id"])
                qty = int(row["quantity"])
                price = float(row["unit_price"])
                disc = float(row["discount_pct"])
            except Exception:
                errors.append(f"row {line}: non-numeric value")
                continue

            sku = str(row["sku_code"]).strip()
            ch = str(row["channel"]).strip()
            reg = str(row["region"]).strip()

            if cid not in cust_ids:
                errors.append(f"row {line}: unknown customer_id {cid}")
                continue
            if sku not in sku_lookup:
                errors.append(f"row {line}: unknown sku_code {sku}")
                continue
            if ch not in CHANNELS:
                errors.append(f"row {line}: invalid channel {ch}")
                continue
            if reg not in REGIONS:
                errors.append(f"row {line}: invalid region {reg}")
                continue
            if qty <= 0 or price <= 0 or not (0.0 <= disc <= 0.8):
                errors.append(f"row {line}: out-of-range qty/price/discount")
                continue

            pid, unit_cogs = sku_lookup[sku]
            gross = round(price * qty, 2)
            disc_amt = round(gross * disc, 2)
            net = round(gross - disc_amt, 2)
            cogs = round(unit_cogs * qty, 2)
            gp = round(net - cogs, 2)
            dkey = int(odt.strftime("%Y%m%d"))

            if dkey not in extra_dates:
                extra_dates[dkey] = (
                    dkey,
                    odt.isoformat(),
                    odt.year,
                    (odt.month - 1) // 3 + 1,
                    odt.month,
                    odt.strftime("%Y-%m"),
                )

            valid_rows.append((
                odt.isoformat(), dkey, cid, pid, ch, reg,
                qty, price, disc, gross, disc_amt, net, cogs, gp,
            ))

        if extra_dates:
            conn.executemany(
                "INSERT OR IGNORE INTO dim_date VALUES (?, ?, ?, ?, ?, ?)",
                list(extra_dates.values()),
            )
        if valid_rows:
            conn.executemany(
                "INSERT INTO fact_orders ("
                "order_date, date_key, customer_id, product_id, channel, region, "
                "quantity, unit_price, discount_pct, gross_revenue, discount_amount, "
                "net_revenue, total_cogs, gross_profit"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                valid_rows,
            )

        received = int(len(df))
        loaded = len(valid_rows)
        rejected = received - loaded
        status = "SUCCESS" if rejected == 0 else ("PARTIAL" if loaded > 0 else "REJECTED")
        notes = "ok" if rejected == 0 else "; ".join(errors[:5])

        conn.execute(
            "INSERT INTO etl_audit_log "
            "(run_timestamp, source_name, rows_received, rows_loaded, rows_rejected, status, notes) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (datetime.now(timezone.utc).isoformat(), source_name, received, loaded, rejected, status, notes),
        )

    return {
        "source_name": source_name,
        "rows_received": received,
        "rows_loaded": loaded,
        "rows_rejected": rejected,
        "status": status,
        "errors": errors[:10],
    }