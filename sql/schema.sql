CREATE TABLE IF NOT EXISTS dim_date (
    date_key INTEGER PRIMARY KEY,
    full_date TEXT NOT NULL UNIQUE,
    year INTEGER NOT NULL,
    quarter INTEGER NOT NULL,
    month INTEGER NOT NULL,
    month_label TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dim_customers (
    customer_id INTEGER PRIMARY KEY,
    signup_date TEXT NOT NULL,
    acquisition_channel TEXT NOT NULL,
    region TEXT NOT NULL,
    city_tier TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dim_products (
    product_id INTEGER PRIMARY KEY,
    sku_code TEXT NOT NULL UNIQUE,
    product_name TEXT NOT NULL,
    category TEXT NOT NULL,
    base_price REAL NOT NULL CHECK(base_price > 0),
    unit_cogs REAL NOT NULL CHECK(unit_cogs > 0)
);

CREATE TABLE IF NOT EXISTS dim_campaigns (
    campaign_id INTEGER PRIMARY KEY AUTOINCREMENT,
    month_label TEXT NOT NULL,
    channel TEXT NOT NULL,
    region TEXT NOT NULL,
    spend_inr REAL NOT NULL CHECK(spend_inr >= 0),
    impressions INTEGER NOT NULL CHECK(impressions >= 0),
    clicks INTEGER NOT NULL CHECK(clicks >= 0),
    UNIQUE(month_label, channel, region)
);

CREATE TABLE IF NOT EXISTS fact_orders (
    order_id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_date TEXT NOT NULL,
    date_key INTEGER NOT NULL,
    customer_id INTEGER NOT NULL,
    product_id INTEGER NOT NULL,
    channel TEXT NOT NULL,
    region TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK(quantity > 0),
    unit_price REAL NOT NULL CHECK(unit_price > 0),
    discount_pct REAL NOT NULL CHECK(discount_pct >= 0 AND discount_pct <= 0.8),
    gross_revenue REAL NOT NULL CHECK(gross_revenue >= 0),
    discount_amount REAL NOT NULL CHECK(discount_amount >= 0),
    net_revenue REAL NOT NULL CHECK(net_revenue >= 0),
    total_cogs REAL NOT NULL CHECK(total_cogs >= 0),
    gross_profit REAL NOT NULL,
    FOREIGN KEY (date_key) REFERENCES dim_date(date_key),
    FOREIGN KEY (customer_id) REFERENCES dim_customers(customer_id),
    FOREIGN KEY (product_id) REFERENCES dim_products(product_id)
);

CREATE TABLE IF NOT EXISTS etl_audit_log (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_timestamp TEXT NOT NULL,
    source_name TEXT NOT NULL,
    rows_received INTEGER NOT NULL,
    rows_loaded INTEGER NOT NULL,
    rows_rejected INTEGER NOT NULL,
    status TEXT NOT NULL,
    notes TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_orders_date_key ON fact_orders(date_key);
CREATE INDEX IF NOT EXISTS idx_orders_order_date ON fact_orders(order_date);
CREATE INDEX IF NOT EXISTS idx_orders_customer_id ON fact_orders(customer_id);
CREATE INDEX IF NOT EXISTS idx_orders_product_id ON fact_orders(product_id);
CREATE INDEX IF NOT EXISTS idx_orders_region_channel ON fact_orders(region, channel);
CREATE INDEX IF NOT EXISTS idx_campaigns_lookup ON dim_campaigns(month_label, channel, region);