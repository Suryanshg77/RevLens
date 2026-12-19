from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
SQL_DIR = ROOT_DIR / "sql"
WEB_DIR = ROOT_DIR / "web"

load_dotenv(ROOT_DIR / ".env")

APP_ENV = os.getenv("APP_ENV", "development")
ADMIN_API_KEY = os.getenv("ADMIN_API_KEY", "local-dev-key-9412")
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "4"))


def resolve_db_path(override: Path | str | None = None) -> Path:
    if override is not None:
        raw = Path(override)
    elif os.getenv("VERCEL") and not os.getenv("DATABASE_PATH"):
        raw = Path("/tmp/revlens.db")
    else:
        raw = Path(os.getenv("DATABASE_PATH", "data/revlens.db"))
    path = raw if raw.is_absolute() else ROOT_DIR / raw
    path.parent.mkdir(parents=True, exist_ok=True)
    return path