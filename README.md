# RevLens

Commercial analytics backend and interactive BI dashboard for diagnosing revenue, margin variance, customer retention, and pricing sensitivity across omnichannel sales data.

Built with Python, FastAPI, SQLite (ANSI SQL star schema), Pandas/NumPy, OpenPyXL, and Plotly.

## Problem Statement

Mid-market D2C and omnichannel teams often track orders, SKU costs, customer cohorts, and marketing spend in disconnected exports. That makes it slow to answer basic commercial questions: why contribution margin shifted between two quarters, which customer cohorts are churning early, which SKUs are leaking margin through discounting, and how much volume a price adjustment will actually cost.

RevLens models 24 months of transaction and campaign data (25,000+ orders, 4,500 customers, 60 SKUs across 4 categories) in a normalised relational star schema and exposes SQL analytics, econometric pricing tools, formula-driven Excel reporting, and Power BI/Tableau exports from one service.

## Features

- **Star-Schema SQL Warehouse:** 5-table relational model (`fact_orders`, `dim_date`, `dim_customers`, `dim_products`, `dim_campaigns`) plus `etl_audit_log`, composite indexes, and reusable SQL views (`vw_monthly_kpis`, `vw_customer_rfm`, `vw_sku_margin`).
- **Pure SQL Analytics Engine:** Parameterised CTE and window-function queries (`LAG`, `MIN OVER`, `NTILE(4)`) powering executive KPIs, exact additive Contribution Margin Variance Bridges (Volume, Price/Mix, Discount, COGS, Marketing Spend), 12-month Cohort Retention matrices, and RFM segmentation.
- **Two-Way Fixed-Effects Price Elasticity & Simulator:** Estimates category-level log-log price elasticity via iterative SKU + Month demeaning to separate genuine price response from traffic growth and Q4 festive seasonality, driving an interactive what-if pricing simulator.
- **Rolling Z-Score Anomaly Detection:** Flags SKU-month discount spikes and margin drops against a shifted trailing 6-month baseline (`shift(1)` to prevent lookahead contamination).
- **Formula-Driven Excel Export (`.xlsx`):** Streams a 4-sheet workbook (`Summary`, `Margin_Bridge`, `Cohorts`, `Order_Sample`) with live Excel formulas (`=SUM`, `=SUMIF`, `=IFERROR`, `=AVERAGE`, `=ROUND`), frozen panes, and formula-injection sanitisation.
- **Power BI / Tableau Star-Schema Pack (`.zip`):** Exports normalised CSV tables alongside `schema.sql`, `views.sql`, and ready-to-use `dax_measures.txt`.
- **Authenticated CSV Ingestion:** Validates schema, foreign keys, and numeric bounds on uploaded order batches via `X-API-Key` protection and records every load in `etl_audit_log`.

## Tech Stack

| Layer | Tools |
| :--- | :--- |
| Backend & API | Python 3.12+, FastAPI, Uvicorn, Pydantic v2 |
| Database & SQL | SQLite (WAL mode, FK enforcement), ANSI SQL (CTEs, window functions) |
| Analytics & Stats | Pandas, NumPy |
| Reporting & BI | OpenPyXL (`.xlsx`), Plotly.js, Tailwind CSS, Star-Schema CSV + DAX export |
| Testing | Pytest, FastAPI TestClient |

## Architecture

```text
revlens/
|-- config.py     # env vars & path resolution
|-- db.py         # SQLite WAL connection manager & schema bootstrap
|-- seed.py       # deterministic 24-month commercial dataset generator
|-- ingest.py     # validated CSV batch loader + etl_audit_log writer
|-- queries.py    # parameterised ANSI SQL modules (KPIs, bridge, cohorts, RFM)
|-- stats.py      # two-way fixed-effects OLS elasticity & rolling Z-score detector
|-- exports.py    # OpenPyXL formula workbook & BI star-schema ZIP builder
`-- server.py     # FastAPI app, API key auth, static dashboard mount
sql/
|-- schema.sql
|-- views.sql
`-- dax_measures.txt
web/
|-- index.html
`-- app.js
tests/
`-- test_revlens.py
```

## Local Setup (Windows PowerShell)

```powershell
git clone https://github.com/Suryanshg77/RevLens.git
cd RevLens
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `.env` to set your preferred `ADMIN_API_KEY`:

```env
APP_ENV=development
DATABASE_PATH=data/revlens.db
ADMIN_API_KEY=your-secret-key
MAX_UPLOAD_MB=5
```

Seed the database and start the app:

```powershell
python -m revlens.seed
uvicorn revlens.server:app --reload
```

- Dashboard: `http://127.0.0.1:8000`
- Interactive API Docs (Swagger): `http://127.0.0.1:8000/docs`

## API Reference

| Method | Endpoint | Auth | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/health` | Public | Health status and Star-Schema table row counts |
| `GET` | `/api/filters` | Public | Available months, regions, channels, and categories |
| `GET` | `/api/overview` | Public | KPI summary, `LAG()` MoM monthly trend, channel & region mix |
| `GET` | `/api/margin-bridge` | Public | Period A vs Period B additive contribution margin bridge |
| `GET` | `/api/cohorts` | Public | Monthly customer cohort retention matrix |
| `GET` | `/api/rfm` | Public | Customer RFM segments via SQL `NTILE(4)` |
| `GET` | `/api/elasticity` | Public | Category-level fixed-effects OLS price elasticities |
| `POST` | `/api/simulate` | Public | What-if list price & discount impact simulation |
| `GET` | `/api/anomalies` | Public | Trailing 6-month Z-score discount & margin anomalies |
| `GET` | `/api/audit-log` | Public | ETL run history and validation status |
| `POST` | `/api/etl/upload` | `X-API-Key` | Upload and validate new order rows (`.csv`, max 5 MB) |
| `GET` | `/api/export/excel` | Public | Download 4-tab formula-driven `.xlsx` report |
| `GET` | `/api/export/bi-pack` | Public | Download `.zip` with Star-Schema CSVs, SQL views, and DAX |

## Database Structure

- `fact_orders` — grain: 1 row per order line (`order_id`, `date_key`, `customer_id`, `product_id`, `channel`, `region`, `quantity`, `unit_price`, `discount_pct`, `gross_revenue`, `discount_amount`, `net_revenue`, `total_cogs`, `gross_profit`)
- `dim_date` — calendar hierarchy (`date_key`, `full_date`, `year`, `quarter`, `month`, `month_label`)
- `dim_customers` — signup date, acquisition channel, region, city tier
- `dim_products` — 60 SKUs across 4 categories with base price and unit COGS
- `dim_campaigns` — monthly channel x region marketing spend, impressions, and clicks
- `etl_audit_log` — ingestion timestamps, loaded/rejected counts, and validation notes

## Running Tests

```powershell
pytest -v
```

Tests verify star-schema accounting identities, exact margin-bridge reconciliation (`diff <= 0.02`), cohort M0=100% & RFM totals, negative category elasticities and anomaly recall, partial CSV rejection handling, `401` auth enforcement on uploads, active Excel formula strings inside streamed `.xlsx` files, and ZIP export completeness.

## Limitations & Next Steps

- Runs on embedded SQLite by default for zero-config portability; migrating to managed PostgreSQL for multi-worker concurrency requires swapping the connection wrapper in `revlens/db.py`.
- Campaign spend is stored at `month x channel x region` grain and allocated proportionally by net revenue share when filtered down to a single product category.
- Planned additions: PostgreSQL backend adapter via SQLAlchemy, confidence intervals on elasticity estimates, and scheduled weekly anomaly alerts.