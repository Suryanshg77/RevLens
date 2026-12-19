from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from revlens.db import query_all
from revlens.queries import build_order_where


def _two_way_demean(series: pd.Series, sku_ids: pd.Series, months: pd.Series, iters: int = 12) -> np.ndarray:
    # Alternating projections remove both SKU fixed effects and month seasonality/traffic growth
    v = series.astype(float).copy()
    has_multi_month = months.nunique() > 1
    for _ in range(iters):
        v = v - v.groupby(sku_ids).transform("mean")
        if has_multi_month:
            v = v - v.groupby(months).transform("mean")
    return v.to_numpy()


def price_elasticity(
    start_month: str | None = None,
    end_month: str | None = None,
    region: str | None = None,
    channel: str | None = None,
    db_path: Path | str | None = None,
) -> list[dict[str, Any]]:
    ow, op = build_order_where(start_month, end_month, region, channel, None)
    rows = query_all(
        f"""
        SELECT
            p.product_id,
            p.category,
            d.month_label,
            SUM(f.quantity) AS qty,
            SUM(f.net_revenue) / SUM(f.quantity) AS eff_price,
            AVG(f.discount_pct) AS avg_disc,
            SUM(f.net_revenue) AS net_rev,
            SUM(f.gross_profit) AS gp
        FROM fact_orders f
        JOIN dim_date d ON f.date_key = d.date_key
        JOIN dim_products p ON f.product_id = p.product_id
        WHERE {ow}
        GROUP BY p.product_id, p.category, d.month_label
        HAVING SUM(f.quantity) > 0 AND SUM(f.net_revenue) > 0
        """,
        op,
        db_path,
    )
    if not rows:
        return []

    df = pd.DataFrame(rows)
    df["ln_q"] = np.log(df["qty"].astype(float))
    df["ln_p"] = np.log(df["eff_price"].astype(float))

    out: list[dict[str, Any]] = []
    for cat, g in df.groupby("category"):
        x = _two_way_demean(g["ln_p"], g["product_id"], g["month_label"])
        y = _two_way_demean(g["ln_q"], g["product_id"], g["month_label"])
        ss_x = float(np.sum(x * x))
        ss_y = float(np.sum(y * y))
        if ss_x > 1e-9 and len(g) >= 5:
            beta = float(np.sum(x * y) / ss_x)
            ss_res = float(np.sum((y - beta * x) ** 2))
            r2 = max(0.0, 1.0 - ss_res / ss_y) if ss_y > 1e-9 else 0.0
        else:
            beta, r2 = -1.0, 0.0

        ae = abs(beta)
        if ae >= 1.25:
            tier, action = "Elastic", "Use targeted promos; avoid broad price hikes."
        elif ae >= 0.85:
            tier, action = "Unit Elastic", "Optimise SKU mix over blanket discounting."
        else:
            tier, action = "Inelastic", "Cut excess discounts or test +3-5% price lift."

        rev = float(g["net_rev"].sum())
        gp = float(g["gp"].sum())
        out.append({
            "category": str(cat),
            "elasticity": round(beta, 3),
            "r_squared": round(r2, 3),
            "observations": int(len(g)),
            "avg_discount_pct": round(float(g["avg_disc"].mean()) * 100.0, 2),
            "gross_margin_pct": round(gp * 100.0 / rev, 2) if rev > 0 else 0.0,
            "tier": tier,
            "action": action,
        })

    out.sort(key=lambda r: r["elasticity"])
    return out


def simulate_pricing(
    category: str,
    price_change_pct: float,
    discount_change_pp: float,
    start_month: str | None = None,
    end_month: str | None = None,
    region: str | None = None,
    channel: str | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    el_list = price_elasticity(start_month, end_month, region, channel, db_path)
    match = next((e for e in el_list if e["category"] == category), None)
    if match is None:
        raise ValueError(f"Unknown or empty category: {category}")

    beta = float(match["elasticity"])
    ow, op = build_order_where(start_month, end_month, region, channel, category)
    base = query_all(
        f"""
        SELECT
            SUM(f.quantity) AS units,
            SUM(f.gross_revenue) AS gross_rev,
            SUM(f.discount_amount) AS disc_amt,
            SUM(f.net_revenue) AS net_rev,
            SUM(f.total_cogs) AS cogs,
            SUM(f.gross_profit) AS gp
        FROM fact_orders f
        JOIN dim_date d ON f.date_key = d.date_key
        JOIN dim_products p ON f.product_id = p.product_id
        WHERE {ow}
        """,
        op,
        db_path,
    )[0]

    units = float(base["units"] or 0.0)
    gross = float(base["gross_rev"] or 0.0)
    disc_amt = float(base["disc_amt"] or 0.0)
    net = float(base["net_rev"] or 0.0)
    cogs = float(base["cogs"] or 0.0)
    gp = float(base["gp"] or 0.0)
    if units <= 0 or gross <= 0:
        raise ValueError("Not enough baseline volume to simulate.")

    list_p = gross / units
    disc_r = disc_amt / gross
    u_cogs = cogs / units
    eff_p0 = list_p * (1.0 - disc_r)

    new_list_p = list_p * (1.0 + price_change_pct / 100.0)
    new_disc_r = float(np.clip(disc_r + discount_change_pp / 100.0, 0.0, 0.70))
    eff_p1 = new_list_p * (1.0 - new_disc_r)

    p_ratio = eff_p1 / eff_p0
    vol_mult = float(np.clip(p_ratio ** beta, 0.25, 2.50))

    p_units = units * vol_mult
    p_net = p_units * eff_p1
    p_gp = p_net - p_units * u_cogs

    return {
        "category": category,
        "elasticity": beta,
        "effective_price_change_pct": round((p_ratio - 1.0) * 100.0, 2),
        "baseline": {
            "units": int(round(units)),
            "net_revenue": round(net, 2),
            "gross_profit": round(gp, 2),
            "gross_margin_pct": round(gp * 100.0 / net, 2) if net else 0.0,
        },
        "projected": {
            "units": int(round(p_units)),
            "net_revenue": round(p_net, 2),
            "gross_profit": round(p_gp, 2),
            "gross_margin_pct": round(p_gp * 100.0 / p_net, 2) if p_net else 0.0,
        },
        "delta": {
            "units": int(round(p_units - units)),
            "units_pct": round((vol_mult - 1.0) * 100.0, 2),
            "net_revenue": round(p_net - net, 2),
            "net_revenue_pct": round((p_net - net) * 100.0 / net, 2) if net else 0.0,
            "gross_profit": round(p_gp - gp, 2),
            "gross_profit_pct": round((p_gp - gp) * 100.0 / gp, 2) if gp else 0.0,
        },
    }


def margin_anomalies(
    start_month: str | None = None,
    end_month: str | None = None,
    region: str | None = None,
    channel: str | None = None,
    category: str | None = None,
    z_threshold: float = 2.0,
    db_path: Path | str | None = None,
) -> list[dict[str, Any]]:
    ow, op = build_order_where(None, None, region, channel, category)
    rows = query_all(
        f"""
        SELECT
            d.month_label,
            p.sku_code,
            p.product_name,
            p.category,
            SUM(f.quantity) AS units_sold,
            ROUND(SUM(f.net_revenue), 2) AS net_revenue,
            AVG(f.discount_pct) * 100.0 AS avg_discount_pct,
            CASE WHEN SUM(f.net_revenue) > 0 THEN SUM(f.gross_profit) * 100.0 / SUM(f.net_revenue) ELSE 0 END AS gross_margin_pct
        FROM fact_orders f
        JOIN dim_date d ON f.date_key = d.date_key
        JOIN dim_products p ON f.product_id = p.product_id
        WHERE {ow}
        GROUP BY d.month_label, p.sku_code, p.product_name, p.category
        ORDER BY p.sku_code, d.month_label
        """,
        op,
        db_path,
    )
    if not rows:
        return []

    df = pd.DataFrame(rows)
    flagged: list[dict[str, Any]] = []

    for sku, g in df.groupby("sku_code"):
        g = g.sort_values("month_label").reset_index(drop=True)
        # shift(1) keeps the current month out of its own rolling baseline
        g["d_mu"] = g["avg_discount_pct"].shift(1).rolling(6, min_periods=4).mean()
        g["d_sd"] = g["avg_discount_pct"].shift(1).rolling(6, min_periods=4).std()
        g["m_mu"] = g["gross_margin_pct"].shift(1).rolling(6, min_periods=4).mean()
        g["m_sd"] = g["gross_margin_pct"].shift(1).rolling(6, min_periods=4).std()

        for _, r in g.iterrows():
            m = str(r["month_label"])
            if start_month and start_month != "ALL" and m < start_month:
                continue
            if end_month and end_month != "ALL" and m > end_month:
                continue
            if pd.isna(r["d_mu"]) or pd.isna(r["m_mu"]):
                continue

            d_z = (float(r["avg_discount_pct"]) - float(r["d_mu"])) / max(float(r["d_sd"] or 0.0), 1.5)
            m_z = (float(r["gross_margin_pct"]) - float(r["m_mu"])) / max(float(r["m_sd"] or 0.0), 1.5)
            if d_z >= z_threshold or m_z <= -z_threshold:
                sev = "CRITICAL" if (d_z >= 3.5 or m_z <= -3.5) else "WARNING"
                flagged.append({
                    "month_label": m,
                    "sku_code": str(sku),
                    "product_name": str(r["product_name"]),
                    "category": str(r["category"]),
                    "units_sold": int(r["units_sold"]),
                    "net_revenue": round(float(r["net_revenue"]), 2),
                    "avg_discount_pct": round(float(r["avg_discount_pct"]), 2),
                    "baseline_discount_pct": round(float(r["d_mu"]), 2),
                    "gross_margin_pct": round(float(r["gross_margin_pct"]), 2),
                    "baseline_margin_pct": round(float(r["m_mu"]), 2),
                    "discount_z": round(d_z, 2),
                    "margin_z": round(m_z, 2),
                    "severity": sev,
                    "note": "Discount spike compressing margin" if d_z >= z_threshold else "Margin drop vs 6m baseline",
                })

    flagged.sort(key=lambda x: (0 if x["severity"] == "CRITICAL" else 1, -abs(x["margin_z"])))
    return flagged[:25]