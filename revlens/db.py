from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Sequence

from revlens.config import SQL_DIR, resolve_db_path

TABLES = (
    "dim_date",
    "dim_customers",
    "dim_products",
    "dim_campaigns",
    "fact_orders",
    "etl_audit_log",
)


@contextmanager
def connect(db_path: Path | str | None = None) -> Iterator[sqlite3.Connection]:
    path = resolve_db_path(db_path)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Path | str | None = None) -> None:
    schema_sql = (SQL_DIR / "schema.sql").read_text(encoding="utf-8")
    views_sql = (SQL_DIR / "views.sql").read_text(encoding="utf-8")
    with connect(db_path) as conn:
        conn.executescript(schema_sql)
        conn.executescript(views_sql)


def query_all(
    sql: str,
    params: Sequence[Any] = (),
    db_path: Path | str | None = None,
) -> list[dict[str, Any]]:
    with connect(db_path) as conn:
        cur = conn.execute(sql, params)
        return [dict(r) for r in cur.fetchall()]


def query_one(
    sql: str,
    params: Sequence[Any] = (),
    db_path: Path | str | None = None,
) -> dict[str, Any] | None:
    with connect(db_path) as conn:
        row = conn.execute(sql, params).fetchone()
        return dict(row) if row is not None else None


def table_counts(db_path: Path | str | None = None) -> dict[str, int]:
    out: dict[str, int] = {}
    with connect(db_path) as conn:
        for tbl in TABLES:
            out[tbl] = int(conn.execute(f"SELECT COUNT(*) AS n FROM {tbl}").fetchone()["n"])
    return out