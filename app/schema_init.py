"""Deterministic PostgreSQL schema initialization for Render / cloud starts.

Order (empty database):
  1. Acquire session-level advisory lock (single initializer).
  2. ``Base.metadata.create_all`` — core tables including ``tenants``.
  3. ``alembic upgrade head`` — billing + complimentary grant revisions.
  4. Idempotent imperative ``migrate_*.py`` scripts (no ``alembic stamp``).
  5. Read-only financial schema verification.

SQLite / local: uses an in-process threading lock (``create_all`` is not
multi-thread safe). Callers may still use ``create_all`` via app startup.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional, Sequence

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

logger = logging.getLogger(__name__)

# Stable key for pg_advisory_lock — DoPOSAI schema init (not a secret).
_PG_SCHEMA_LOCK_KEY = 882_046_011

# In-process lock for SQLite / non-PG (create_all is not multi-thread safe there).
_THREAD_SCHEMA_LOCK = threading.Lock()

REPO_ROOT = Path(__file__).resolve().parent.parent

# Imperative scripts after create_all + alembic. Fail-closed on non-zero exit.
_IMPERATIVE_SCRIPTS: Sequence[Sequence[str]] = (
    ("migrate_billing_paynow.py",),
    ("migrate_enterprise.py",),
    ("migrate_refunds.py",),
    ("migrate_financial_accuracy.py",),  # apply (mutates schema/backfills); not --verify
    ("migrate_import_jobs.py",),
    ("migrate_whatsapp.py",),
    ("migrate_remove_legacy_brand.py",),
    ("migrate_analytics_indexes.py",),
    ("migrate_product_name_length.py",),
    ("migrate_receipt_design.py",),
    ("migrate_products_list_index.py",),
)


def is_postgresql_url(url: str) -> bool:
    u = (url or "").strip().lower()
    return u.startswith("postgresql:") or u.startswith("postgres:")


def schema_init_already_done() -> bool:
    return os.environ.get("POS_SCHEMA_INIT_DONE", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )


@contextmanager
def postgres_schema_lock(engine: Engine) -> Iterator[None]:
    """Serialize schema init across processes (PG) or threads (SQLite/local).

    PostgreSQL: session-level ``pg_advisory_lock`` (connection held open).
    Other dialects: in-process threading lock (``create_all`` is not MT-safe).
    """
    if engine.dialect.name != "postgresql":
        with _THREAD_SCHEMA_LOCK:
            yield
        return

    lock_conn = engine.connect()
    try:
        lock_conn.execute(
            text("SELECT pg_advisory_lock(:k)"), {"k": _PG_SCHEMA_LOCK_KEY}
        )
        lock_conn.commit()
        logger.info("Acquired PostgreSQL schema advisory lock")
        try:
            yield
        finally:
            try:
                lock_conn.execute(
                    text("SELECT pg_advisory_unlock(:k)"),
                    {"k": _PG_SCHEMA_LOCK_KEY},
                )
                lock_conn.commit()
            except Exception as exc:  # noqa: BLE001 — unlock best-effort
                logger.warning("Could not release schema advisory lock: %s", exc)
    finally:
        lock_conn.close()


def _register_models() -> None:
    # Import side-effects register tables on Base.metadata.
    import app.models  # noqa: F401
    import app.saas_models  # noqa: F401
    import app.quotation_models  # noqa: F401
    import app.accounting_models  # noqa: F401
    import app.enterprise_models  # noqa: F401
    import app.billing.models  # noqa: F401
    import app.whatsapp.models  # noqa: F401


def create_core_metadata(engine: Engine) -> None:
    """Create all known ORM tables (idempotent). Ensures ``tenants`` exists first.

    Callers that may race (Render init, FastAPI bootstrap, tests) must hold
    ``postgres_schema_lock`` around this call.
    """
    from app.database import Base

    _register_models()
    Base.metadata.create_all(bind=engine)
    tables = set(inspect(engine).get_table_names())
    if "tenants" not in tables:
        raise RuntimeError(
            "create_all completed but tenants table is missing — aborting schema init"
        )
    logger.info(
        "create_all complete (%s tables present; tenants=ok)",
        len(tables),
    )


def run_alembic_upgrade(engine: Engine) -> None:
    """Apply Alembic revisions to head. Does not stamp over failures.

    Does **not** rewrite ``DATABASE_URL``. ``str(engine.url)`` redacts passwords
    (``***``), which would break Alembic and child migration processes.
    ``alembic/env.py`` already reads the process ``DATABASE_URL``.
    """
    from alembic import command
    from alembic.config import Config

    # engine is unused for the URL (kept for API symmetry / future dialect checks).
    _ = engine
    if not (os.environ.get("DATABASE_URL") or "").strip():
        raise RuntimeError(
            "DATABASE_URL must be set for alembic upgrade (do not derive from str(engine.url))"
        )

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "alembic"))
    command.upgrade(cfg, "head")
    logger.info("alembic upgrade head completed")


def _run_script(args: Sequence[str], *, env: Optional[dict] = None) -> None:
    cmd = [sys.executable, str(REPO_ROOT / args[0]), *args[1:]]
    # Log argv only — never dump env (may contain DATABASE_URL secrets).
    logger.info("Running %s", " ".join(cmd))
    completed = subprocess.run(
        cmd,
        cwd=str(REPO_ROOT),
        env=env or os.environ.copy(),
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"Schema init step failed ({completed.returncode}): {' '.join(cmd)}"
        )


def run_imperative_migrations() -> None:
    for args in _IMPERATIVE_SCRIPTS:
        _run_script(args)


def verify_financial_schema_only(engine: Engine) -> None:
    """Read-only financial checklist; mutates nothing."""
    from app.financial_schema import verify_financial_schema

    checklist = verify_financial_schema(engine)
    missing = [k for k, ok in checklist.items() if not ok]
    if missing:
        raise RuntimeError(
            "Financial schema verification failed; missing: " + ", ".join(missing)
        )
    logger.info("Financial schema verification passed")


def assert_billing_and_grants(engine: Engine) -> None:
    tables = set(inspect(engine).get_table_names())
    required = {
        "tenants",
        "subscriptions",
        "subscription_payments",
        "billing_logs",
        "complimentary_access_grants",
    }
    missing = sorted(required - tables)
    if missing:
        raise RuntimeError(
            "Required billing/grant tables missing after init: " + ", ".join(missing)
        )
    indexes = {
        idx["name"]
        for idx in inspect(engine).get_indexes("complimentary_access_grants")
    }
    # Alembic 0003 / create_all should provide tenant_id index at minimum.
    if not any("tenant" in (name or "") for name in indexes):
        logger.warning(
            "complimentary_access_grants has no tenant-related index names: %s",
            sorted(indexes),
        )


def initialize_schema(engine: Engine, *, include_imperative: bool = True) -> None:
    """Full ordered schema initialization under advisory lock (PostgreSQL)."""
    with postgres_schema_lock(engine):
        create_core_metadata(engine)
        run_alembic_upgrade(engine)
        if include_imperative:
            run_imperative_migrations()
            # Read-only check after apply (CLI --verify must not mutate).
            _run_script(("migrate_financial_accuracy.py", "--verify"))
        assert_billing_and_grants(engine)
    logger.info("Schema initialization finished successfully")
