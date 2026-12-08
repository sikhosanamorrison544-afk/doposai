#!/usr/bin/env python3
"""Foreground PostgreSQL schema initialization for Render (fail-closed).

Invoked by ``scripts/render_start.sh`` before Gunicorn binds. Uses
``app.schema_init.initialize_schema``:

  create_all (incl. tenants) → alembic upgrade head → imperative migrates
  → read-only financial --verify.

Exit codes:
  0 — success, or skipped (non-PostgreSQL / SKIP_STARTUP_MIGRATIONS)
  1 — initialization failed (do not start the web process)
"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [render_db_init] %(message)s",
)
logger = logging.getLogger("render_db_init")


def main() -> int:
    if os.environ.get("SKIP_STARTUP_MIGRATIONS", "").strip() == "1":
        logger.info("SKIP_STARTUP_MIGRATIONS=1 — schema init skipped")
        return 0

    from app.config import DATABASE_URL
    from app.database import engine
    from app.schema_init import initialize_schema, is_postgresql_url

    if not is_postgresql_url(DATABASE_URL):
        logger.info("DATABASE_URL is not PostgreSQL — schema init skipped")
        return 0

    try:
        initialize_schema(engine, include_imperative=True)
    except Exception:
        logger.exception("FATAL: database schema initialization failed")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
