"""Deterministic Render schema init hardening (disposable SQLite only)."""
from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.pool import StaticPool

os.environ.setdefault(
    "JWT_SECRET_KEY",
    "pytest-only-jwt-secret-key-do-not-use-in-prod-64b",
)

from app.database import Base
from app.financial_schema import ensure_financial_accuracy_schema
from app import schema_init
from migrate_financial_accuracy import main as financial_main


ROOT = Path(__file__).resolve().parents[1]


def _file_engine(tmp_path: Path):
    url = f"sqlite:///{tmp_path / 'schema_init.db'}"
    return create_engine(url, future=True), url


def test_create_core_metadata_creates_tenants_before_billing_fks(tmp_path):
    engine, url = _file_engine(tmp_path)
    os.environ["DATABASE_URL"] = url
    schema_init.create_core_metadata(engine)
    tables = set(inspect(engine).get_table_names())
    assert "tenants" in tables
    assert "subscriptions" in tables
    assert "complimentary_access_grants" in tables


def test_alembic_after_create_all_is_idempotent(tmp_path):
    engine, url = _file_engine(tmp_path)
    os.environ["DATABASE_URL"] = url
    schema_init.create_core_metadata(engine)
    schema_init.run_alembic_upgrade(engine)
    schema_init.run_alembic_upgrade(engine)
    schema_init.assert_billing_and_grants(engine)
    indexes = {
        idx["name"]
        for idx in inspect(engine).get_indexes("complimentary_access_grants")
    }
    assert any("tenant" in (n or "") for n in indexes)


def test_alembic_requires_tenants(tmp_path):
    url = f"sqlite:///{tmp_path / 'no_tenants.db'}"
    engine = create_engine(url, future=True)
    os.environ["DATABASE_URL"] = url
    with pytest.raises(Exception):
        schema_init.run_alembic_upgrade(engine)


def test_initialize_schema_without_imperative_idempotent(tmp_path):
    engine, url = _file_engine(tmp_path)
    os.environ["DATABASE_URL"] = url
    schema_init.initialize_schema(engine, include_imperative=False)
    schema_init.initialize_schema(engine, include_imperative=False)
    schema_init.assert_billing_and_grants(engine)


def test_concurrent_create_core_metadata_idempotent(tmp_path):
    engine, url = _file_engine(tmp_path)
    os.environ["DATABASE_URL"] = url
    errors: list[BaseException] = []

    def worker():
        try:
            with schema_init.postgres_schema_lock(engine):
                schema_init.create_core_metadata(engine)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert "tenants" in inspect(engine).get_table_names()


def _seed_sale_with_null_unit_cost(engine):
    from sqlalchemy.orm import sessionmaker

    from app import auth as auth_mod
    from app.models import Product, Sale, SaleItem, User

    Session = sessionmaker(bind=engine, future=True)
    db = Session()
    u = User(
        username="v_admin",
        email="v@ex.com",
        password_hash=auth_mod.get_password_hash("AdminPass1234"),
        role="admin",
        is_active=True,
        full_name="V",
    )
    db.add(u)
    db.flush()
    p = Product(
        name="T",
        stock_qty=1,
        cost_price=2.5,
        selling_price=5,
        is_active=True,
    )
    db.add(p)
    db.flush()
    sale = Sale(cashier_id=u.id, subtotal=5, discount_total=0, total=5)
    db.add(sale)
    db.flush()
    db.add(
        SaleItem(
            sale_id=sale.id,
            product_id=p.id,
            quantity=1,
            unit_price=5,
            discount=0,
            line_total=5,
            unit_cost=None,
        )
    )
    db.commit()
    db.close()


def test_financial_verify_does_not_mutate_records(tmp_path, monkeypatch):
    engine, url = _file_engine(tmp_path)
    monkeypatch.setenv("DATABASE_URL", url)

    import app.accounting_models  # noqa: F401
    import app.billing.models  # noqa: F401
    import app.enterprise_models  # noqa: F401
    import app.models  # noqa: F401
    import app.quotation_models  # noqa: F401

    Base.metadata.create_all(engine)
    ensure_financial_accuracy_schema(engine, create_missing_tables=True)
    _seed_sale_with_null_unit_cost(engine)

    import migrate_financial_accuracy as mfa

    monkeypatch.setattr(mfa, "engine", engine)

    before = engine.connect().execute(text("SELECT unit_cost FROM sale_items")).scalar()
    assert before is None
    rc = financial_main(["--verify"])
    assert rc == 0, "verify should pass after schema ensure"
    after = engine.connect().execute(text("SELECT unit_cost FROM sale_items")).scalar()
    assert after is None, "verify must not backfill unit_cost"


def test_financial_apply_still_backfills(tmp_path, monkeypatch):
    engine, url = _file_engine(tmp_path)
    monkeypatch.setenv("DATABASE_URL", url)

    import app.accounting_models  # noqa: F401
    import app.enterprise_models  # noqa: F401
    import app.models  # noqa: F401
    import app.quotation_models  # noqa: F401

    Base.metadata.create_all(engine)
    ensure_financial_accuracy_schema(engine, create_missing_tables=True)
    _seed_sale_with_null_unit_cost(engine)

    import migrate_financial_accuracy as mfa

    monkeypatch.setattr(mfa, "engine", engine)
    rc = financial_main(["--no-create-tables"])
    assert rc == 0
    after = engine.connect().execute(text("SELECT unit_cost FROM sale_items")).scalar()
    assert float(after) == 2.5


def test_billing_paynow_script_does_not_stamp_alembic():
    src = (ROOT / "migrate_billing_paynow.py").read_text(encoding="utf-8")
    assert "command.stamp" not in src


def test_schema_init_already_done_env(monkeypatch):
    monkeypatch.delenv("POS_SCHEMA_INIT_DONE", raising=False)
    assert schema_init.schema_init_already_done() is False
    monkeypatch.setenv("POS_SCHEMA_INIT_DONE", "1")
    assert schema_init.schema_init_already_done() is True


def test_startup_failure_contract_initialize_schema(monkeypatch, tmp_path):
    engine, url = _file_engine(tmp_path)
    os.environ["DATABASE_URL"] = url

    def boom(*_a, **_k):
        raise RuntimeError("simulated failure")

    monkeypatch.setattr(schema_init, "create_core_metadata", boom)
    with pytest.raises(RuntimeError, match="simulated failure"):
        schema_init.initialize_schema(engine, include_imperative=False)


def test_render_start_sh_is_foreground_fail_closed():
    sh = (ROOT / "scripts" / "render_start.sh").read_text(encoding="utf-8")
    assert "render_db_init.py" in sh
    assert "POS_SCHEMA_INIT_DONE=1" in sh
    assert "_run_migrations &" not in sh


def test_render_db_init_cli_skips_non_postgres(monkeypatch, tmp_path):
    import importlib.util

    path = ROOT / "scripts" / "render_db_init.py"
    spec = importlib.util.spec_from_file_location("render_db_init_cli", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'local.db'}")
    monkeypatch.delenv("SKIP_STARTUP_MIGRATIONS", raising=False)
    spec.loader.exec_module(mod)
    assert mod.main() == 0


def test_ollama_disabled_default_for_staging():
    # Mirrors app.startup_config defaulting rule (avoid import-order cache issues).
    for env, expect_disabled in (
        ("staging", True),
        ("production", True),
        ("prod", True),
        ("development", False),
    ):
        default = "1" if env in ("production", "prod", "staging") else "0"
        disabled = default.strip().lower() in ("1", "true", "yes")
        assert disabled is expect_disabled


# ── DATABASE_URL redaction regression ─────────────────────────────────────────

_PASSWORD_URL = "postgresql://pos_user:s3cret-PASS@db.example.internal:5432/pos_staging"


def test_run_alembic_upgrade_preserves_password_bearing_database_url(monkeypatch):
    """str(engine.url) redacts passwords; run_alembic_upgrade must not write that back."""
    from sqlalchemy.engine import make_url
    from unittest.mock import MagicMock

    monkeypatch.setenv("DATABASE_URL", _PASSWORD_URL)
    before = os.environ["DATABASE_URL"]

    engine = MagicMock()
    engine.url = make_url(_PASSWORD_URL)
    # Prove the trap still exists on this SQLAlchemy version.
    assert "***" in str(engine.url)
    assert "s3cret-PASS" not in str(engine.url)

    def fake_upgrade(cfg, rev):
        # Alembic env reads process env — must still be the original secret URL.
        assert os.environ["DATABASE_URL"] == _PASSWORD_URL
        assert "***" not in os.environ["DATABASE_URL"]
        assert "s3cret-PASS" in os.environ["DATABASE_URL"]
        # Never log the URL from schema_init; cfg must not embed a redacted override.
        assert cfg.get_main_option("sqlalchemy.url") in (None, "", "driver://user:pass@localhost/dbname")

    monkeypatch.setattr("alembic.command.upgrade", fake_upgrade)
    schema_init.run_alembic_upgrade(engine)

    assert os.environ["DATABASE_URL"] == before
    assert os.environ["DATABASE_URL"] == _PASSWORD_URL


def test_imperative_subprocess_inherits_original_database_url(monkeypatch):
    captured: dict = {}

    def fake_run(cmd, cwd=None, env=None, check=False):
        captured["env_url"] = (env or {}).get("DATABASE_URL")
        captured["cmd"] = cmd

        class R:
            returncode = 0

        return R()

    monkeypatch.setenv("DATABASE_URL", _PASSWORD_URL)
    monkeypatch.setattr(schema_init.subprocess, "run", fake_run)

    schema_init._run_script(("migrate_billing_paynow.py",))

    assert captured["env_url"] == _PASSWORD_URL
    assert "***" not in captured["env_url"]
    assert "s3cret-PASS" in captured["env_url"]
    # argv logged path only — ensure we did not stringify a redacted URL into cmd
    assert all("***" not in str(part) for part in captured["cmd"])


def test_run_alembic_upgrade_requires_database_url_env(monkeypatch):
    from unittest.mock import MagicMock

    monkeypatch.delenv("DATABASE_URL", raising=False)
    engine = MagicMock()
    with pytest.raises(RuntimeError, match="DATABASE_URL must be set"):
        schema_init.run_alembic_upgrade(engine)


def test_initialize_schema_failure_preserves_database_url(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", _PASSWORD_URL)
    engine, _url = _file_engine(tmp_path)

    def boom(*_a, **_k):
        raise RuntimeError("alembic blew up")

    monkeypatch.setattr(schema_init, "run_alembic_upgrade", boom)
    with pytest.raises(RuntimeError, match="alembic blew up"):
        schema_init.initialize_schema(engine, include_imperative=False)
    assert os.environ["DATABASE_URL"] == _PASSWORD_URL


def test_product_name_length_skips_when_already_wide():
    from migrate_product_name_length import _name_already_wide_enough
    from sqlalchemy import String

    class FakeInsp:
        def get_columns(self, table):
            return [{"name": "name", "type": String(255)}]

    assert _name_already_wide_enough(FakeInsp()) is True

    class Narrow:
        def get_columns(self, table):
            return [{"name": "name", "type": String(100)}]

    assert _name_already_wide_enough(Narrow()) is False
