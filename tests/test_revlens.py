from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from revlens.config import ADMIN_API_KEY
from revlens.db import query_one, table_counts
from revlens.ingest import ingest_orders_csv
from revlens.queries import cohort_retention, margin_bridge, overview, rfm_segments
from revlens.seed import seed_database
from revlens.server import create_app
from revlens.stats import margin_anomalies, price_elasticity, simulate_pricing


@pytest.fixture(scope="module")
def test_db(tmp_path_factory) -> Path:
    db_file = tmp_path_factory.mktemp("revlens_db") / "test.db"
    seed_database(db_file, reset=True)
    return db_file


@pytest.fixture(scope="module")
def client(test_db: Path) -> TestClient:
    app = create_app(db_path=test_db)
    with TestClient(app) as c:
        yield c


def test_seed_counts_and_accounting_identity(test_db: Path):
    counts = table_counts(test_db)
    assert counts["dim_products"] == 60
    assert counts["dim_customers"] == 4500
    assert counts["dim_campaigns"] == 480
    assert counts["fact_orders"] > 20000

    check = query_one(
        "SELECT MAX(ABS((gross_revenue - discount_amount) - net_revenue)) AS rev_err, "
        "MAX(ABS((net_revenue - total_cogs) - gross_profit)) AS gp_err FROM fact_orders",
        db_path=test_db,
    )
    assert check["rev_err"] < 0.02
    assert check["gp_err"] < 0.02


def test_margin_bridge_reconciles_exactly(test_db: Path):
    mb = margin_bridge("2025-07", "2025-12", "2026-07", "2026-12", db_path=test_db)
    assert abs(mb["reconciliation_diff"]) <= 0.02
    assert len(mb["steps"]) == 7


def test_cohorts_and_rfm(test_db: Path):
    coh = cohort_retention(db_path=test_db)
    assert coh["total_cohorts"] == 24
    for row in coh["cohorts"]:
        assert row["retention"][0] == 100.0

    rfm = rfm_segments(db_path=test_db)
    ov = overview(db_path=test_db)
    assert rfm["total_customers"] == ov["kpis"]["active_customers"]
    share_sum = sum(s["revenue_share_pct"] for s in rfm["segments"])
    assert 99.0 <= share_sum <= 101.0


def test_elasticity_and_anomalies(test_db: Path):
    el = price_elasticity(db_path=test_db)
    by_cat = {r["category"]: r["elasticity"] for r in el}
    assert len(by_cat) == 4
    assert all(val < 0 for val in by_cat.values())
    assert by_cat["Electronics"] < by_cat["Personal Care"]

    sim = simulate_pricing("Personal Care", price_change_pct=5.0, discount_change_pp=-2.0, db_path=test_db)
    assert sim["projected"]["gross_profit"] > sim["baseline"]["gross_profit"]

    anoms = margin_anomalies(db_path=test_db)
    flagged_skus = {(a["month_label"], a["sku_code"]) for a in anoms}
    assert ("2026-12", "SKU-HK-004") in flagged_skus
    assert ("2026-11", "SKU-EL-001") in flagged_skus


def test_csv_ingestion_partial_validation(test_db: Path):
    sample_csv = (
        "order_date,customer_id,sku_code,channel,region,quantity,unit_price,discount_pct\n"
        "2026-12-16,1,SKU-EL-001,Direct Web,North,2,4999,0.10\n"
        "2026-12-16,999999,SKU-EL-001,Direct Web,North,1,4999,0.10\n"
        "bad-date,1,SKU-EL-001,Direct Web,North,1,4999,0.10\n"
    ).encode("utf-8")
    res = ingest_orders_csv(sample_csv, source_name="pytest_batch.csv", db_path=test_db)
    assert res["rows_received"] == 3
    assert res["rows_loaded"] == 1
    assert res["rows_rejected"] == 2
    assert res["status"] == "PARTIAL"


def test_api_endpoints_and_exports(client: TestClient):
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/overview").status_code == 200
    assert client.get("/api/filters").status_code == 200

    sim_res = client.post("/api/simulate", json={"category": "Electronics", "price_change_pct": 3, "discount_change_pp": -1})
    assert sim_res.status_code == 200

    # Upload must fail without valid API key
    csv_payload = ("test.csv", b"order_date,customer_id,sku_code,channel,region,quantity,unit_price,discount_pct\n2026-12-17,1,SKU-PC-001,Mobile App,West,1,899,0.05\n", "text/csv")
    unauth = client.post("/api/etl/upload", files={"file": csv_payload})
    assert unauth.status_code == 401

    auth = client.post("/api/etl/upload", headers={"X-API-Key": ADMIN_API_KEY}, files={"file": csv_payload})
    assert auth.status_code == 200
    assert auth.json()["rows_loaded"] == 1

    # Verify streamed Excel workbook actually contains active formulas
    xl_res = client.get("/api/export/excel")
    assert xl_res.status_code == 200
    wb = load_workbook(io.BytesIO(xl_res.content), data_only=False)
    assert set(wb.sheetnames) == {"Summary", "Margin_Bridge", "Cohorts", "Order_Sample"}
    assert str(wb["Summary"]["F5"].value).startswith("=IFERROR(")
    assert str(wb["Margin_Bridge"]["B10"].value).startswith("=SUM(")
    assert str(wb["Order_Sample"]["M2"].value).startswith("=J2*K2")

    # Verify BI Star-Schema ZIP bundle
    bi_res = client.get("/api/export/bi-pack")
    assert bi_res.status_code == 200
    with zipfile.ZipFile(io.BytesIO(bi_res.content)) as zf:
        names = set(zf.namelist())
        assert "star_schema/fact_orders.csv" in names
        assert "star_schema/dim_products.csv" in names
        assert "sql/views.sql" in names
        assert "sql/dax_measures.txt" in names