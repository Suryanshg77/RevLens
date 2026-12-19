from __future__ import annotations

from pathlib import Path
from typing import Any

from revlens.db import query_all, query_one


def build_order_where(
    start_month: str | None = None,
    end_month: str | None = None,
    region: str | None = None,
    channel: str | None = None,
    category: str | None = None,
) -> tuple[str, list[Any]]:
    clauses = ["1=1"]
    params: list[Any] = []
    if start_month and start_month != "ALL":
        clauses.append("d.month_label >= ?")
        params.append(start_month)
    if end_month and end_month != "ALL":
        clauses.append("d.month_label <= ?")
        params.append(end_month)
    if region and region != "ALL":
        clauses.append("f.region = ?")
        params.append(region)
    if channel and channel != "ALL":
        clauses.append("f.channel = ?")
        params.append(channel)
    if category and category != "ALL":
        clauses.append("p.category = ?")
        params.append(category)
    return " AND ".join(clauses), params


def _campaign_where(
    start_month: str | None = None,
    end_month: str | None = None,
    region: str | None = None,
    channel: str | None = None,
) -> tuple[str, list[Any]]:
    clauses = ["1=1"]
    params: list[Any] = []
    if start_month and start_month != "ALL":
        clauses.append("month_label >= ?")
        params.append(start_month)
    if end_month and end_month != "ALL":
        clauses.append("month_label <= ?")
        params.append(end_month)
    if region and region != "ALL":
        clauses.append("region = ?")
        params.append(region)
    if channel and channel != "ALL":
        clauses.append("channel = ?")
        params.append(channel)
    return " AND ".join(clauses), params


def _spend_allocation_ratio(
    start_month: str | None,
    end_month: str | None,
    region: str | None,
    channel: str | None,
    category: str | None,
    db_path: Path | str | None = None,
) -> float:
    # Campaigns sit at channel x region grain, so allocate spend by revenue share when filtered by category
    if not category or category == "ALL":
        return 1.0
    cw, cp = build_order_where(start_month, end_month, region, channel, category)
    aw, ap = build_order_where(start_month, end_month, region, channel, None)
    base_sql = (
        "SELECT COALESCE(SUM(f.net_revenue), 0) AS rev FROM fact_orders f "
        "JOIN dim_date d ON f.date_key = d.date_key "
        "JOIN dim_products p ON f.product_id = p.product_id WHERE "
    )
    c_rev = float((query_one(base_sql + cw, cp, db_path) or {}).get("rev", 0.0))
    a_rev = float((query_one(base_sql + aw, ap, db_path) or {}).get("rev", 0.0))
    return (c_rev / a_rev) if a_rev > 0 else 0.0


def filter_options(db_path: Path | str | None = None) -> dict[str, list[str]]:
    return {
        "months": [
            r["month_label"]
            for r in query_all(
                "SELECT DISTINCT d.month_label FROM fact_orders f "
                "JOIN dim_date d ON f.date_key = d.date_key ORDER BY d.month_label",
                db_path=db_path,
            )
        ],
        "regions": [r["region"] for r in query_all("SELECT DISTINCT region FROM fact_orders ORDER BY region", db_path=db_path)],
        "channels": [r["channel"] for r in query_all("SELECT DISTINCT channel FROM fact_orders ORDER BY channel", db_path=db_path)],
        "categories": [r["category"] for r in query_all("SELECT DISTINCT category FROM dim_products ORDER BY category", db_path=db_path)],
    }


def overview(
    start_month: str | None = None,
    end_month: str | None = None,
    region: str | None = None,
    channel: str | None = None,
    category: str | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    ow, op = build_order_where(start_month, end_month, region, channel, category)
    cw, cp = _campaign_where(start_month, end_month, region, channel)
    share = _spend_allocation_ratio(start_month, end_month, region, channel, category, db_path)

    kpi = query_one(
        f"""
        SELECT
            COUNT(f.order_id) AS total_orders,
            COUNT(DISTINCT f.customer_id) AS active_customers,
            COALESCE(SUM(f.quantity), 0) AS total_units,
            ROUND(COALESCE(SUM(f.gross_revenue), 0), 2) AS gross_revenue,
            ROUND(COALESCE(SUM(f.discount_amount), 0), 2) AS discount_amount,
            ROUND(COALESCE(SUM(f.net_revenue), 0), 2) AS net_revenue,
            ROUND(COALESCE(SUM(f.total_cogs), 0), 2) AS total_cogs,
            ROUND(COALESCE(SUM(f.gross_profit), 0), 2) AS gross_profit
        FROM fact_orders f
        JOIN dim_date d ON f.date_key = d.date_key
        JOIN dim_products p ON f.product_id = p.product_id
        WHERE {ow}
        """,
        op,
        db_path,
    )
    spend_row = query_one(f"SELECT COALESCE(SUM(spend_inr), 0) AS spend FROM dim_campaigns WHERE {cw}", cp, db_path)
    spend = round(float(spend_row["spend"]) * share, 2)
    net_rev = float(kpi["net_revenue"])
    gp = float(kpi["gross_profit"])
    cm = round(gp - spend, 2)
    orders = int(kpi["total_orders"])
    customers = int(kpi["active_customers"])

    trend = query_all(
        f"""
        WITH m_orders AS (
            SELECT
                d.month_label,
                COUNT(f.order_id) AS orders,
                COUNT(DISTINCT f.customer_id) AS active_customers,
                SUM(f.quantity) AS units,
                ROUND(SUM(f.net_revenue), 2) AS net_revenue,
                ROUND(SUM(f.gross_profit), 2) AS gross_profit,
                ROUND(AVG(f.discount_pct) * 100.0, 2) AS avg_discount_pct
            FROM fact_orders f
            JOIN dim_date d ON f.date_key = d.date_key
            JOIN dim_products p ON f.product_id = p.product_id
            WHERE {ow}
            GROUP BY d.month_label
        ),
        m_spend AS (
            SELECT month_label, ROUND(SUM(spend_inr) * ?, 2) AS marketing_spend
            FROM dim_campaigns
            WHERE {cw}
            GROUP BY month_label
        ),
        merged AS (
            SELECT
                o.*,
                COALESCE(s.marketing_spend, 0) AS marketing_spend,
                ROUND(o.gross_profit - COALESCE(s.marketing_spend, 0), 2) AS contribution_margin
            FROM m_orders o
            LEFT JOIN m_spend s ON o.month_label = s.month_label
        )
        SELECT
            month_label, orders, active_customers, units, net_revenue, gross_profit,
            avg_discount_pct, marketing_spend, contribution_margin,
            CASE WHEN net_revenue > 0 THEN ROUND(gross_profit * 100.0 / net_revenue, 2) ELSE 0 END AS gross_margin_pct,
            CASE WHEN net_revenue > 0 THEN ROUND(contribution_margin * 100.0 / net_revenue, 2) ELSE 0 END AS contribution_margin_pct,
            CASE
                WHEN LAG(net_revenue) OVER (ORDER BY month_label) > 0
                THEN ROUND((net_revenue - LAG(net_revenue) OVER (ORDER BY month_label)) * 100.0 / LAG(net_revenue) OVER (ORDER BY month_label), 2)
                ELSE NULL
            END AS mom_growth_pct
        FROM merged
        ORDER BY month_label
        """,
        [*op, share, *cp],
        db_path,
    )

    channels = query_all(
        f"""
        WITH ch_o AS (
            SELECT f.channel, COUNT(f.order_id) AS orders,
                   ROUND(SUM(f.net_revenue), 2) AS net_revenue,
                   ROUND(SUM(f.gross_profit), 2) AS gross_profit
            FROM fact_orders f
            JOIN dim_date d ON f.date_key = d.date_key
            JOIN dim_products p ON f.product_id = p.product_id
            WHERE {ow}
            GROUP BY f.channel
        ),
        ch_s AS (
            SELECT channel, ROUND(SUM(spend_inr) * ?, 2) AS marketing_spend
            FROM dim_campaigns
            WHERE {cw}
            GROUP BY channel
        )
        SELECT
            o.channel, o.orders, o.net_revenue, o.gross_profit,
            COALESCE(s.marketing_spend, 0) AS marketing_spend,
            ROUND(o.gross_profit - COALESCE(s.marketing_spend, 0), 2) AS contribution_margin,
            CASE WHEN o.net_revenue > 0 THEN ROUND(o.gross_profit * 100.0 / o.net_revenue, 2) ELSE 0 END AS gross_margin_pct,
            CASE WHEN COALESCE(s.marketing_spend, 0) > 0 THEN ROUND(o.net_revenue / s.marketing_spend, 2) ELSE 0 END AS roas
        FROM ch_o o
        LEFT JOIN ch_s s ON o.channel = s.channel
        ORDER BY o.net_revenue DESC
        """,
        [*op, share, *cp],
        db_path,
    )

    regions = query_all(
        f"""
        SELECT
            f.region,
            COUNT(f.order_id) AS orders,
            ROUND(SUM(f.net_revenue), 2) AS net_revenue,
            ROUND(SUM(f.gross_profit), 2) AS gross_profit,
            CASE WHEN SUM(f.net_revenue) > 0 THEN ROUND(SUM(f.gross_profit) * 100.0 / SUM(f.net_revenue), 2) ELSE 0 END AS gross_margin_pct
        FROM fact_orders f
        JOIN dim_date d ON f.date_key = d.date_key
        JOIN dim_products p ON f.product_id = p.product_id
        WHERE {ow}
        GROUP BY f.region
        ORDER BY net_revenue DESC
        """,
        op,
        db_path,
    )

    return {
        "kpis": {
            "total_orders": orders,
            "active_customers": customers,
            "total_units": int(kpi["total_units"]),
            "gross_revenue": float(kpi["gross_revenue"]),
            "discount_amount": float(kpi["discount_amount"]),
            "net_revenue": net_rev,
            "total_cogs": float(kpi["total_cogs"]),
            "gross_profit": gp,
            "marketing_spend": spend,
            "contribution_margin": cm,
            "gross_margin_pct": round(gp * 100.0 / net_rev, 2) if net_rev > 0 else 0.0,
            "contribution_margin_pct": round(cm * 100.0 / net_rev, 2) if net_rev > 0 else 0.0,
            "aov": round(net_rev / orders, 2) if orders > 0 else 0.0,
            "roas": round(net_rev / spend, 2) if spend > 0 else 0.0,
            "blended_cac": round(spend / customers, 2) if customers > 0 else 0.0,
            "latest_mom_growth_pct": trend[-1]["mom_growth_pct"] if trend else None,
        },
        "monthly_trend": trend,
        "channel_mix": channels,
        "region_mix": regions,
    }


def _period_totals(
    start_m: str,
    end_m: str,
    region: str | None,
    channel: str | None,
    category: str | None,
    db_path: Path | str | None,
) -> dict[str, float]:
    ow, op = build_order_where(start_m, end_m, region, channel, category)
    cw, cp = _campaign_where(start_m, end_m, region, channel)
    share = _spend_allocation_ratio(start_m, end_m, region, channel, category, db_path)

    r = query_one(
        f"""
        SELECT
            COALESCE(SUM(f.quantity), 0) AS units,
            COALESCE(SUM(f.gross_revenue), 0) AS gross_rev,
            COALESCE(SUM(f.discount_amount), 0) AS disc_amt,
            COALESCE(SUM(f.net_revenue), 0) AS net_rev,
            COALESCE(SUM(f.total_cogs), 0) AS cogs,
            COALESCE(SUM(f.gross_profit), 0) AS gp
        FROM fact_orders f
        JOIN dim_date d ON f.date_key = d.date_key
        JOIN dim_products p ON f.product_id = p.product_id
        WHERE {ow}
        """,
        op,
        db_path,
    )
    spend = float(query_one(f"SELECT COALESCE(SUM(spend_inr), 0) AS s FROM dim_campaigns WHERE {cw}", cp, db_path)["s"]) * share
    units = float(r["units"])
    gross = float(r["gross_rev"])
    disc = float(r["disc_amt"])
    cogs = float(r["cogs"])
    gp = float(r["gp"])

    return {
        "units": units,
        "net_rev": float(r["net_rev"]),
        "gp": gp,
        "spend": spend,
        "cm": gp - spend,
        "u_price": (gross / units) if units > 0 else 0.0,
        "u_disc": (disc / units) if units > 0 else 0.0,
        "u_cogs": (cogs / units) if units > 0 else 0.0,
    }


def margin_bridge(
    p1_start: str = "2025-07",
    p1_end: str = "2025-12",
    p2_start: str = "2026-07",
    p2_end: str = "2026-12",
    region: str | None = None,
    channel: str | None = None,
    category: str | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    a = _period_totals(p1_start, p1_end, region, channel, category, db_path)
    b = _period_totals(p2_start, p2_end, region, channel, category, db_path)

    unit_gp_a = a["u_price"] - a["u_disc"] - a["u_cogs"]
    vol = (b["units"] - a["units"]) * unit_gp_a
    price_mix = b["units"] * (b["u_price"] - a["u_price"])
    discount = -b["units"] * (b["u_disc"] - a["u_disc"])
    cogs = -b["units"] * (b["u_cogs"] - a["u_cogs"])
    mkt = -(b["spend"] - a["spend"])

    cm_a = round(a["cm"], 2)
    cm_b = round(b["cm"], 2)
    delta = round(cm_b - cm_a, 2)
    driver_sum = round(vol + price_mix + discount + cogs + mkt, 2)

    return {
        "period_a": {
            "range": f"{p1_start} to {p1_end}",
            "net_revenue": round(a["net_rev"], 2),
            "gross_profit": round(a["gp"], 2),
            "marketing_spend": round(a["spend"], 2),
            "contribution_margin": cm_a,
            "units": int(a["units"]),
        },
        "period_b": {
            "range": f"{p2_start} to {p2_end}",
            "net_revenue": round(b["net_rev"], 2),
            "gross_profit": round(b["gp"], 2),
            "marketing_spend": round(b["spend"], 2),
            "contribution_margin": cm_b,
            "units": int(b["units"]),
        },
        "total_delta": delta,
        "driver_sum": driver_sum,
        "reconciliation_diff": round(delta - driver_sum, 2),
        "steps": [
            {"name": f"Period A ({p1_start}..{p1_end})", "value": cm_a, "type": "absolute"},
            {"name": "Volume", "value": round(vol, 2), "type": "relative"},
            {"name": "Price / Mix", "value": round(price_mix, 2), "type": "relative"},
            {"name": "Discount", "value": round(discount, 2), "type": "relative"},
            {"name": "COGS", "value": round(cogs, 2), "type": "relative"},
            {"name": "Marketing Spend", "value": round(mkt, 2), "type": "relative"},
            {"name": f"Period B ({p2_start}..{p2_end})", "value": cm_b, "type": "total"},
        ],
    }


def cohort_retention(
    region: str | None = None,
    channel: str | None = None,
    category: str | None = None,
    max_months: int = 12,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    ow, op = build_order_where(None, None, region, channel, category)
    rows = query_all(
        f"""
        WITH base AS (
            SELECT f.customer_id, d.month_label AS order_month
            FROM fact_orders f
            JOIN dim_date d ON f.date_key = d.date_key
            JOIN dim_products p ON f.product_id = p.product_id
            WHERE {ow}
        ),
        tagged AS (
            SELECT
                customer_id,
                order_month,
                MIN(order_month) OVER (PARTITION BY customer_id) AS cohort_month
            FROM base
        ),
        activity AS (
            SELECT
                cohort_month,
                (
                    (CAST(substr(order_month, 1, 4) AS INTEGER) - CAST(substr(cohort_month, 1, 4) AS INTEGER)) * 12
                    + (CAST(substr(order_month, 6, 2) AS INTEGER) - CAST(substr(cohort_month, 6, 2) AS INTEGER))
                ) AS month_idx,
                COUNT(DISTINCT customer_id) AS active_users
            FROM tagged
            GROUP BY cohort_month, month_idx
        ),
        sizes AS (
            SELECT cohort_month, active_users AS cohort_size
            FROM activity
            WHERE month_idx = 0
        )
        SELECT
            a.cohort_month,
            s.cohort_size,
            a.month_idx,
            a.active_users,
            ROUND(a.active_users * 100.0 / s.cohort_size, 1) AS retention_pct
        FROM activity a
        JOIN sizes s ON a.cohort_month = s.cohort_month
        WHERE a.month_idx < ?
        ORDER BY a.cohort_month, a.month_idx
        """,
        [*op, max_months],
        db_path,
    )

    matrix: dict[str, dict[str, Any]] = {}
    for r in rows:
        cm = r["cohort_month"]
        if cm not in matrix:
            matrix[cm] = {"cohort_month": cm, "cohort_size": int(r["cohort_size"]), "retention": [None] * max_months}
        idx = int(r["month_idx"])
        if 0 <= idx < max_months:
            matrix[cm]["retention"][idx] = float(r["retention_pct"])

    all_rows = list(matrix.values())
    return {
        "max_months": max_months,
        "total_cohorts": len(all_rows),
        "cohorts": all_rows[-12:],
    }


def rfm_segments(
    start_month: str | None = None,
    end_month: str | None = None,
    region: str | None = None,
    channel: str | None = None,
    category: str | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    ow, op = build_order_where(start_month, end_month, region, channel, category)
    segs = query_all(
        f"""
        WITH filtered AS (
            SELECT f.customer_id, f.order_id, f.order_date, f.net_revenue
            FROM fact_orders f
            JOIN dim_date d ON f.date_key = d.date_key
            JOIN dim_products p ON f.product_id = p.product_id
            WHERE {ow}
        ),
        ref_dt AS (SELECT MAX(order_date) AS max_dt FROM filtered),
        cust AS (
            SELECT
                customer_id,
                CAST(julianday((SELECT max_dt FROM ref_dt)) - julianday(MAX(order_date)) AS INTEGER) AS recency_days,
                COUNT(order_id) AS frequency,
                SUM(net_revenue) AS monetary
            FROM filtered
            GROUP BY customer_id
        ),
        scored AS (
            SELECT
                *,
                NTILE(4) OVER (ORDER BY recency_days DESC) AS r_score,
                NTILE(4) OVER (ORDER BY frequency ASC) AS f_score,
                NTILE(4) OVER (ORDER BY monetary ASC) AS m_score
            FROM cust
        ),
        labeled AS (
            SELECT
                *,
                CASE
                    WHEN r_score >= 3 AND f_score >= 3 AND m_score >= 3 THEN 'Champions'
                    WHEN r_score >= 3 AND f_score >= 2 THEN 'Loyal'
                    WHEN r_score >= 3 AND f_score = 1 THEN 'New / Promising'
                    WHEN r_score <= 2 AND f_score >= 3 THEN 'At Risk'
                    ELSE 'Hibernating'
                END AS segment
            FROM scored
        )
        SELECT
            segment,
            COUNT(customer_id) AS customer_count,
            ROUND(AVG(recency_days), 1) AS avg_recency_days,
            ROUND(AVG(frequency), 2) AS avg_frequency,
            ROUND(SUM(monetary), 2) AS total_revenue,
            ROUND(AVG(monetary), 2) AS avg_customer_value
        FROM labeled
        GROUP BY segment
        ORDER BY total_revenue DESC
        """,
        op,
        db_path,
    )

    tot_cust = sum(int(s["customer_count"]) for s in segs)
    tot_rev = sum(float(s["total_revenue"]) for s in segs)
    for s in segs:
        s["customer_share_pct"] = round(int(s["customer_count"]) * 100.0 / tot_cust, 1) if tot_cust else 0.0
        s["revenue_share_pct"] = round(float(s["total_revenue"]) * 100.0 / tot_rev, 1) if tot_rev else 0.0

    return {"total_customers": tot_cust, "total_revenue": round(tot_rev, 2), "segments": segs}


def audit_log(limit: int = 20, db_path: Path | str | None = None) -> list[dict[str, Any]]:
    return query_all(
        "SELECT run_id, run_timestamp, source_name, rows_received, rows_loaded, rows_rejected, status, notes "
        "FROM etl_audit_log ORDER BY run_id DESC LIMIT ?",
        [limit],
        db_path,
    )


def order_sample(
    start_month: str | None = None,
    end_month: str | None = None,
    region: str | None = None,
    channel: str | None = None,
    category: str | None = None,
    limit: int = 500,
    db_path: Path | str | None = None,
) -> list[dict[str, Any]]:
    ow, op = build_order_where(start_month, end_month, region, channel, category)
    return query_all(
        f"""
        SELECT
            f.order_id, f.order_date, d.month_label, f.customer_id,
            p.sku_code, p.product_name, p.category, f.channel, f.region,
            f.quantity, f.unit_price, f.discount_pct,
            f.gross_revenue, f.discount_amount, f.net_revenue, f.total_cogs, f.gross_profit
        FROM fact_orders f
        JOIN dim_date d ON f.date_key = d.date_key
        JOIN dim_products p ON f.product_id = p.product_id
        WHERE {ow}
        ORDER BY f.order_date DESC, f.order_id DESC
        LIMIT ?
        """,
        [*op, limit],
        db_path,
    )