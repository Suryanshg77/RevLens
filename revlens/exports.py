from __future__ import annotations

import csv
import io
import zipfile
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from revlens.config import SQL_DIR
from revlens.db import query_all
from revlens.queries import cohort_retention, margin_bridge, order_sample, overview

HDR_FILL = PatternFill("solid", fgColor="1E293B")
SUB_FILL = PatternFill("solid", fgColor="F1F5F9")
HDR_FONT = Font(color="FFFFFF", bold=True, size=10)
BOLD_FONT = Font(bold=True, size=10)
TITLE_FONT = Font(bold=True, size=13, color="0F172A")
INR_FMT = "#,##0"
PCT_FMT = "0.0%"
DEC_FMT = "0.00"


def _safe_str(val: Any) -> Any:
    # Neutralise leading spreadsheet formula triggers in text values
    if isinstance(val, str) and val[:1] in ("=", "+", "-", "@"):
        return "'" + val
    return val


def _style_header(ws, row_idx: int, col_count: int) -> None:
    for c in range(1, col_count + 1):
        cell = ws.cell(row=row_idx, column=c)
        cell.fill = HDR_FILL
        cell.font = HDR_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")


def _autofit(ws, max_width: int = 28) -> None:
    for col in ws.columns:
        letter = get_column_letter(col[0].column)
        width = max((len(str(c.value or "")) for c in col), default=8)
        ws.column_dimensions[letter].width = min(max(width + 3, 11), max_width)


def build_excel_pack(
    start_month: str | None = None,
    end_month: str | None = None,
    region: str | None = None,
    channel: str | None = None,
    category: str | None = None,
    db_path: Path | str | None = None,
) -> bytes:
    ov = overview(start_month, end_month, region, channel, category, db_path)
    mb = margin_bridge(region=region, channel=channel, category=category, db_path=db_path)
    coh = cohort_retention(region, channel, category, db_path=db_path)
    sample = order_sample(start_month, end_month, region, channel, category, limit=500, db_path=db_path)

    wb = Workbook()

    # Sheet 1: Summary (monthly P&L with active Excel formulas + SUMIF category rollup)
    ws = wb.active
    ws.title = "Summary"
    ws["A1"] = "RevLens Commercial Summary"
    ws["A1"].font = TITLE_FONT
    ws["A2"] = f"Filters: {start_month or 'ALL'} to {end_month or 'ALL'} | Region: {region or 'ALL'} | Channel: {channel or 'ALL'} | Category: {category or 'ALL'}"

    headers = [
        "Month", "Orders", "Units", "Net Revenue (INR)", "Gross Profit (INR)",
        "Gross Margin %", "Marketing Spend (INR)", "Contribution (INR)", "Contribution %", "ROAS",
    ]
    for c, h in enumerate(headers, start=1):
        ws.cell(row=4, column=c, value=h)
    _style_header(ws, 4, len(headers))

    trend = ov["monthly_trend"]
    start_r = 5
    for idx, m in enumerate(trend):
        r = start_r + idx
        ws.cell(r, 1, m["month_label"])
        ws.cell(r, 2, m["orders"]).number_format = INR_FMT
        ws.cell(r, 3, m["units"]).number_format = INR_FMT
        ws.cell(r, 4, m["net_revenue"]).number_format = INR_FMT
        ws.cell(r, 5, m["gross_profit"]).number_format = INR_FMT
        ws.cell(r, 6, f"=IFERROR(E{r}/D{r},0)").number_format = PCT_FMT
        ws.cell(r, 7, m["marketing_spend"]).number_format = INR_FMT
        ws.cell(r, 8, f"=E{r}-G{r}").number_format = INR_FMT
        ws.cell(r, 9, f"=IFERROR(H{r}/D{r},0)").number_format = PCT_FMT
        ws.cell(r, 10, f"=IFERROR(D{r}/G{r},0)").number_format = DEC_FMT

    end_r = max(start_r, start_r + len(trend) - 1)
    tot_r = end_r + 1
    ws.cell(tot_r, 1, "Total").font = BOLD_FONT
    for col in (2, 3, 4, 5, 7):
        ltr = get_column_letter(col)
        cell = ws.cell(tot_r, col, f"=SUM({ltr}{start_r}:{ltr}{end_r})")
        cell.font = BOLD_FONT
        cell.number_format = INR_FMT
    ws.cell(tot_r, 6, f"=IFERROR(E{tot_r}/D{tot_r},0)").number_format = PCT_FMT
    ws.cell(tot_r, 8, f"=E{tot_r}-G{tot_r}").number_format = INR_FMT
    ws.cell(tot_r, 9, f"=IFERROR(H{tot_r}/D{tot_r},0)").number_format = PCT_FMT
    ws.cell(tot_r, 10, f"=IFERROR(D{tot_r}/G{tot_r},0)").number_format = DEC_FMT
    for c in range(1, len(headers) + 1):
        ws.cell(tot_r, c).fill = SUB_FILL
        ws.cell(tot_r, c).font = BOLD_FONT

    cat_hdr = tot_r + 3
    ws.cell(cat_hdr - 1, 1, "Recent 500-Order Sample Breakdown (SUMIF)").font = BOLD_FONT
    for c, h in enumerate(["Category", "Sample Net Revenue", "Sample Gross Profit", "Sample Margin %"], start=1):
        ws.cell(cat_hdr, c, h)
    _style_header(ws, cat_hdr, 4)

    sample_end = max(2, len(sample) + 1)
    for i, cat in enumerate(["Electronics", "Home & Kitchen", "Personal Care", "Athleisure"]):
        r = cat_hdr + 1 + i
        ws.cell(r, 1, cat)
        ws.cell(r, 2, f"=SUMIF(Order_Sample!$G$2:$G${sample_end},A{r},Order_Sample!$O$2:$O${sample_end})").number_format = INR_FMT
        ws.cell(r, 3, f"=SUMIF(Order_Sample!$G$2:$G${sample_end},A{r},Order_Sample!$Q$2:$Q${sample_end})").number_format = INR_FMT
        ws.cell(r, 4, f"=IFERROR(C{r}/B{r},0)").number_format = PCT_FMT

    ws.freeze_panes = "A5"
    _autofit(ws)

    # Sheet 2: Margin Bridge
    ws_mb = wb.create_sheet("Margin_Bridge")
    ws_mb["A1"] = "Contribution Margin Variance Bridge (INR)"
    ws_mb["A1"].font = TITLE_FONT
    for c, h in enumerate(["Component", "Amount (INR)", "Step Type"], start=1):
        ws_mb.cell(3, c, h)
    _style_header(ws_mb, 3, 3)

    steps = mb["steps"]
    for idx, step in enumerate(steps[:-1]):
        r = 4 + idx
        ws_mb.cell(r, 1, step["name"])
        ws_mb.cell(r, 2, step["value"]).number_format = INR_FMT
        ws_mb.cell(r, 3, step["type"])

    calc_r = 4 + len(steps) - 1
    ws_mb.cell(calc_r, 1, "Period B (Formula Sum)").font = BOLD_FONT
    ws_mb.cell(calc_r, 2, f"=SUM(B4:B{calc_r - 1})").number_format = INR_FMT
    ws_mb.cell(calc_r, 2).font = BOLD_FONT
    ws_mb.cell(calc_r, 3, "formula")

    act_r = calc_r + 1
    ws_mb.cell(act_r, 1, steps[-1]["name"]).font = BOLD_FONT
    ws_mb.cell(act_r, 2, steps[-1]["value"]).number_format = INR_FMT
    ws_mb.cell(act_r, 2).font = BOLD_FONT
    ws_mb.cell(act_r, 3, "actual")

    chk_r = act_r + 1
    ws_mb.cell(chk_r, 1, "Reconciliation Check")
    ws_mb.cell(chk_r, 2, f"=ROUND(B{calc_r}-B{act_r},2)").number_format = DEC_FMT
    ws_mb.cell(chk_r, 3, "must equal 0")
    ws_mb.freeze_panes = "A4"
    _autofit(ws_mb)

    # Sheet 3: Cohort Retention
    ws_c = wb.create_sheet("Cohorts")
    ws_c["A1"] = "Monthly Customer Cohort Retention (%)"
    ws_c["A1"].font = TITLE_FONT
    c_headers = ["Cohort", "Size"] + [f"M{i}" for i in range(coh["max_months"])]
    for c, h in enumerate(c_headers, start=1):
        ws_c.cell(3, c, h)
    _style_header(ws_c, 3, len(c_headers))

    c_start = 4
    for idx, row in enumerate(coh["cohorts"]):
        r = c_start + idx
        ws_c.cell(r, 1, row["cohort_month"])
        ws_c.cell(r, 2, row["cohort_size"]).number_format = INR_FMT
        for m_i, val in enumerate(row["retention"]):
            if val is not None:
                ws_c.cell(r, 3 + m_i, val / 100.0).number_format = PCT_FMT

    c_end = max(c_start, c_start + len(coh["cohorts"]) - 1)
    avg_r = c_end + 1
    ws_c.cell(avg_r, 1, "Average").font = BOLD_FONT
    ws_c.cell(avg_r, 2, f"=AVERAGE(B{c_start}:B{c_end})").number_format = INR_FMT
    for m_i in range(coh["max_months"]):
        ltr = get_column_letter(3 + m_i)
        cell = ws_c.cell(avg_r, 3 + m_i, f'=IFERROR(AVERAGE({ltr}{c_start}:{ltr}{c_end}),"")')
        cell.number_format = PCT_FMT
        cell.font = BOLD_FONT
    ws_c.freeze_panes = "C4"
    _autofit(ws_c)

    # Sheet 4: Order Sample (with formula columns for Gross, Discount, Net, Gross Profit)
    ws_o = wb.create_sheet("Order_Sample")
    o_headers = [
        "Order ID", "Order Date", "Month", "Customer ID", "SKU", "Product", "Category",
        "Channel", "Region", "Qty", "Unit Price", "Discount %",
        "Gross Revenue", "Discount Amt", "Net Revenue", "COGS", "Gross Profit",
    ]
    for c, h in enumerate(o_headers, start=1):
        ws_o.cell(1, c, h)
    _style_header(ws_o, 1, len(o_headers))

    for idx, row in enumerate(sample, start=2):
        ws_o.cell(idx, 1, row["order_id"])
        ws_o.cell(idx, 2, row["order_date"])
        ws_o.cell(idx, 3, row["month_label"])
        ws_o.cell(idx, 4, row["customer_id"])
        ws_o.cell(idx, 5, _safe_str(row["sku_code"]))
        ws_o.cell(idx, 6, _safe_str(row["product_name"]))
        ws_o.cell(idx, 7, _safe_str(row["category"]))
        ws_o.cell(idx, 8, _safe_str(row["channel"]))
        ws_o.cell(idx, 9, _safe_str(row["region"]))
        ws_o.cell(idx, 10, row["quantity"])
        ws_o.cell(idx, 11, row["unit_price"]).number_format = INR_FMT
        ws_o.cell(idx, 12, row["discount_pct"]).number_format = PCT_FMT
        ws_o.cell(idx, 13, f"=J{idx}*K{idx}").number_format = INR_FMT
        ws_o.cell(idx, 14, f"=M{idx}*L{idx}").number_format = INR_FMT
        ws_o.cell(idx, 15, f"=M{idx}-N{idx}").number_format = INR_FMT
        ws_o.cell(idx, 16, row["total_cogs"]).number_format = INR_FMT
        ws_o.cell(idx, 17, f"=O{idx}-P{idx}").number_format = INR_FMT

    ws_o.freeze_panes = "A2"
    _autofit(ws_o)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_bi_zip(db_path: Path | str | None = None) -> bytes:
    buf = io.BytesIO()
    tables = ("dim_date", "dim_customers", "dim_products", "dim_campaigns", "fact_orders")

    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for tbl in tables:
            rows = query_all(f"SELECT * FROM {tbl}", db_path=db_path)
            s_io = io.StringIO()
            if rows:
                writer = csv.DictWriter(s_io, fieldnames=list(rows[0].keys()))
                writer.writeheader()
                for r in rows:
                    writer.writerow({k: _safe_str(v) for k, v in r.items()})
            zf.writestr(f"star_schema/{tbl}.csv", s_io.getvalue())

        for sql_file in ("schema.sql", "views.sql", "dax_measures.txt"):
            path = SQL_DIR / sql_file
            if path.exists():
                zf.writestr(f"sql/{sql_file}", path.read_text(encoding="utf-8"))

    return buf.getvalue()