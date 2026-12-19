DROP VIEW IF EXISTS vw_monthly_kpis;
CREATE VIEW vw_monthly_kpis AS
WITH order_agg AS (
    SELECT
        d.month_label,
        COUNT(DISTINCT f.order_id) AS total_orders,
        COUNT(DISTINCT f.customer_id) AS active_customers,
        SUM(f.quantity) AS total_units,
        ROUND(SUM(f.gross_revenue), 2) AS gross_revenue,
        ROUND(SUM(f.discount_amount), 2) AS discount_amount,
        ROUND(SUM(f.net_revenue), 2) AS net_revenue,
        ROUND(SUM(f.total_cogs), 2) AS total_cogs,
        ROUND(SUM(f.gross_profit), 2) AS gross_profit
    FROM fact_orders f
    JOIN dim_date d ON f.date_key = d.date_key
    GROUP BY d.month_label
),
spend_agg AS (
    SELECT month_label, ROUND(SUM(spend_inr), 2) AS marketing_spend
    FROM dim_campaigns
    GROUP BY month_label
)
SELECT
    o.month_label,
    o.total_orders,
    o.active_customers,
    o.total_units,
    o.gross_revenue,
    o.discount_amount,
    o.net_revenue,
    o.total_cogs,
    o.gross_profit,
    COALESCE(s.marketing_spend, 0) AS marketing_spend,
    ROUND(o.gross_profit - COALESCE(s.marketing_spend, 0), 2) AS contribution_margin,
    CASE WHEN o.net_revenue > 0 THEN ROUND(o.gross_profit * 100.0 / o.net_revenue, 2) ELSE 0 END AS gross_margin_pct,
    CASE WHEN COALESCE(s.marketing_spend, 0) > 0 THEN ROUND(o.net_revenue / s.marketing_spend, 2) ELSE 0 END AS roas
FROM order_agg o
LEFT JOIN spend_agg s ON o.month_label = s.month_label
ORDER BY o.month_label;

DROP VIEW IF EXISTS vw_customer_rfm;
CREATE VIEW vw_customer_rfm AS
WITH ref_dt AS (
    SELECT MAX(order_date) AS max_dt FROM fact_orders
),
cust AS (
    SELECT
        f.customer_id,
        c.region,
        c.acquisition_channel,
        CAST(julianday((SELECT max_dt FROM ref_dt)) - julianday(MAX(f.order_date)) AS INTEGER) AS recency_days,
        COUNT(f.order_id) AS frequency,
        ROUND(SUM(f.net_revenue), 2) AS monetary_value
    FROM fact_orders f
    JOIN dim_customers c ON f.customer_id = c.customer_id
    GROUP BY f.customer_id, c.region, c.acquisition_channel
),
scored AS (
    SELECT
        *,
        NTILE(4) OVER (ORDER BY recency_days DESC) AS r_score,
        NTILE(4) OVER (ORDER BY frequency ASC) AS f_score,
        NTILE(4) OVER (ORDER BY monetary_value ASC) AS m_score
    FROM cust
)
SELECT
    customer_id,
    region,
    acquisition_channel,
    recency_days,
    frequency,
    monetary_value,
    r_score,
    f_score,
    m_score,
    CASE
        WHEN r_score >= 3 AND f_score >= 3 AND m_score >= 3 THEN 'Champions'
        WHEN r_score >= 3 AND f_score >= 2 THEN 'Loyal'
        WHEN r_score >= 3 AND f_score = 1 THEN 'New / Promising'
        WHEN r_score <= 2 AND f_score >= 3 THEN 'At Risk'
        ELSE 'Hibernating'
    END AS rfm_segment
FROM scored;

DROP VIEW IF EXISTS vw_sku_margin;
CREATE VIEW vw_sku_margin AS
SELECT
    d.month_label,
    p.sku_code,
    p.product_name,
    p.category,
    SUM(f.quantity) AS units_sold,
    ROUND(SUM(f.net_revenue), 2) AS net_revenue,
    ROUND(SUM(f.gross_profit), 2) AS gross_profit,
    ROUND(AVG(f.discount_pct) * 100.0, 2) AS avg_discount_pct,
    CASE WHEN SUM(f.net_revenue) > 0 THEN ROUND(SUM(f.gross_profit) * 100.0 / SUM(f.net_revenue), 2) ELSE 0 END AS gross_margin_pct
FROM fact_orders f
JOIN dim_date d ON f.date_key = d.date_key
JOIN dim_products p ON f.product_id = p.product_id
GROUP BY d.month_label, p.sku_code, p.product_name, p.category;