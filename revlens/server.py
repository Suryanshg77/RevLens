from __future__ import annotations

import hmac
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from revlens.config import ADMIN_API_KEY, MAX_UPLOAD_MB, WEB_DIR, resolve_db_path
from revlens.db import init_db, table_counts
from revlens.exports import build_bi_zip, build_excel_pack
from revlens.ingest import ingest_orders_csv
from revlens.queries import audit_log, cohort_retention, filter_options, margin_bridge, overview, rfm_segments
from revlens.seed import seed_database
from revlens.stats import margin_anomalies, price_elasticity, simulate_pricing


class SimRequest(BaseModel):
    category: str
    price_change_pct: float = Field(..., ge=-40.0, le=40.0)
    discount_change_pp: float = Field(..., ge=-30.0, le=30.0)
    start_month: str | None = None
    end_month: str | None = None
    region: str | None = None
    channel: str | None = None


def _require_api_key(x_api_key: str | None = Header(default=None, alias="X-API-Key")) -> None:
    if not x_api_key or not hmac.compare_digest(x_api_key, ADMIN_API_KEY):
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key header.")


def create_app(db_path: Path | str | None = None) -> FastAPI:
    resolved_db = resolve_db_path(db_path)
    db_lock = threading.Lock()
    db_state = {"ready": False}

    def ensure_db() -> None:
        if db_state["ready"]:
            return
        with db_lock:
            if not db_state["ready"]:
                init_db(resolved_db)
                seed_database(resolved_db, reset=False)
                db_state["ready"] = True

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        ensure_db()
        yield

    app = FastAPI(title="RevLens API", version="1.0.0", lifespan=lifespan)
    app.state.db_path = resolved_db

    @app.middleware("http")
    async def init_on_first_api_call(request: Request, call_next):
        if request.url.path.startswith("/api/"):
            ensure_db()
        return await call_next(request)

    if WEB_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        return Response(status_code=204)

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "tables": table_counts(resolved_db)}

    @app.get("/api/filters")
    def get_filters() -> dict[str, list[str]]:
        return filter_options(resolved_db)

    @app.get("/api/overview")
    def get_overview(
        start_month: str | None = Query(default=None),
        end_month: str | None = Query(default=None),
        region: str | None = Query(default=None),
        channel: str | None = Query(default=None),
        category: str | None = Query(default=None),
    ) -> dict[str, Any]:
        return overview(start_month, end_month, region, channel, category, resolved_db)

    @app.get("/api/margin-bridge")
    def get_margin_bridge(
        p1_start: str = Query(default="2025-07"),
        p1_end: str = Query(default="2025-12"),
        p2_start: str = Query(default="2026-07"),
        p2_end: str = Query(default="2026-12"),
        region: str | None = Query(default=None),
        channel: str | None = Query(default=None),
        category: str | None = Query(default=None),
    ) -> dict[str, Any]:
        return margin_bridge(p1_start, p1_end, p2_start, p2_end, region, channel, category, resolved_db)

    @app.get("/api/cohorts")
    def get_cohorts(
        region: str | None = Query(default=None),
        channel: str | None = Query(default=None),
        category: str | None = Query(default=None),
    ) -> dict[str, Any]:
        return cohort_retention(region, channel, category, db_path=resolved_db)

    @app.get("/api/rfm")
    def get_rfm(
        start_month: str | None = Query(default=None),
        end_month: str | None = Query(default=None),
        region: str | None = Query(default=None),
        channel: str | None = Query(default=None),
        category: str | None = Query(default=None),
    ) -> dict[str, Any]:
        return rfm_segments(start_month, end_month, region, channel, category, resolved_db)

    @app.get("/api/elasticity")
    def get_elasticity(
        start_month: str | None = Query(default=None),
        end_month: str | None = Query(default=None),
        region: str | None = Query(default=None),
        channel: str | None = Query(default=None),
    ) -> list[dict[str, Any]]:
        return price_elasticity(start_month, end_month, region, channel, resolved_db)

    @app.post("/api/simulate")
    def post_simulate(body: SimRequest) -> dict[str, Any]:
        try:
            return simulate_pricing(
                body.category,
                body.price_change_pct,
                body.discount_change_pp,
                body.start_month,
                body.end_month,
                body.region,
                body.channel,
                resolved_db,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/anomalies")
    def get_anomalies(
        start_month: str | None = Query(default=None),
        end_month: str | None = Query(default=None),
        region: str | None = Query(default=None),
        channel: str | None = Query(default=None),
        category: str | None = Query(default=None),
        z_threshold: float = Query(default=2.0, ge=1.0, le=5.0),
    ) -> list[dict[str, Any]]:
        return margin_anomalies(start_month, end_month, region, channel, category, z_threshold, resolved_db)

    @app.get("/api/audit-log")
    def get_audit(limit: int = Query(default=20, ge=1, le=100)) -> list[dict[str, Any]]:
        return audit_log(limit, resolved_db)

    @app.post("/api/etl/upload", dependencies=[Depends(_require_api_key)])
    async def upload_orders(file: UploadFile = File(...)) -> dict[str, Any]:
        if not file.filename or not file.filename.lower().endswith(".csv"):
            raise HTTPException(status_code=400, detail="Only .csv files are accepted.")
        raw = await file.read()
        if len(raw) > MAX_UPLOAD_MB * 1024 * 1024:
            raise HTTPException(status_code=413, detail=f"File exceeds {MAX_UPLOAD_MB} MB limit.")
        try:
            return ingest_orders_csv(raw, source_name=file.filename, db_path=resolved_db)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/export/excel")
    def export_excel(
        start_month: str | None = Query(default=None),
        end_month: str | None = Query(default=None),
        region: str | None = Query(default=None),
        channel: str | None = Query(default=None),
        category: str | None = Query(default=None),
    ) -> Response:
        content = build_excel_pack(start_month, end_month, region, channel, category, resolved_db)
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="revlens_report.xlsx"'},
        )

    @app.get("/api/export/bi-pack")
    def export_bi() -> Response:
        content = build_bi_zip(resolved_db)
        return Response(
            content=content,
            media_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="revlens_star_schema.zip"'},
        )

    return app


app = create_app()