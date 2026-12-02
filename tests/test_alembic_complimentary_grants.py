"""Alembic 0003 — complimentary_access_grants (additive, idempotent)."""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.billing.models  # noqa: F401
import app.models  # noqa: F401
import app.quotation_models  # noqa: F401
from app.billing.models import ComplimentaryAccessGrant
from app.database import Base
from app.quotation_models import Tenant

ROOT = Path(__file__).resolve().parents[1]


def _alembic_cfg(db_url: str) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def _bootstrap_tenants_only(engine) -> None:
    Base.metadata.create_all(
        bind=engine,
        tables=[Base.metadata.tables["tenants"]],
    )


def _bootstrap_tenants_and_billing(engine) -> None:
    """Simulates post–0002 / create_all billing (without complimentary table)."""
    Base.metadata.create_all(
        bind=engine,
        tables=[
            Base.metadata.tables["tenants"],
            Base.metadata.tables["subscriptions"],
            Base.metadata.tables["subscription_payments"],
            Base.metadata.tables["billing_logs"],
        ],
    )


def _model_column_names() -> set[str]:
    return {c.name for c in ComplimentaryAccessGrant.__table__.columns}


@pytest.fixture()
def disposable_sqlite_tenants_only(tmp_path):
    db_path = tmp_path / "migrate_test.db"
    url = f"sqlite:///{db_path}"
    os.environ["DATABASE_URL"] = url
    engine = create_engine(url, connect_args={"check_same_thread": False})
    _bootstrap_tenants_only(engine)
    yield url, engine
    engine.dispose()


@pytest.fixture()
def disposable_sqlite_billing_stamped(tmp_path):
    """Tenants + billing via create_all; stamped at 0002 (no grants table)."""
    db_path = tmp_path / "migrate_bootstrap.db"
    url = f"sqlite:///{db_path}"
    os.environ["DATABASE_URL"] = url
    engine = create_engine(url, connect_args={"check_same_thread": False})
    _bootstrap_tenants_and_billing(engine)
    command.stamp(_alembic_cfg(url), "0002_billing_subscriptions")
    yield url, engine
    engine.dispose()


def test_migration_creates_table_matching_model(disposable_sqlite_tenants_only):
    url, engine = disposable_sqlite_tenants_only
    command.upgrade(_alembic_cfg(url), "head")
    insp = inspect(engine)
    assert insp.has_table("complimentary_access_grants")
    db_cols = {c["name"] for c in insp.get_columns("complimentary_access_grants")}
    assert _model_column_names() <= db_cols
    idx_names = {i["name"] for i in insp.get_indexes("complimentary_access_grants")}
    for name, _ in (
        ("ix_complimentary_access_grants_tenant_id", ("tenant_id",)),
        ("ix_complimentary_access_grants_reason", ("reason",)),
        ("ix_complimentary_access_grants_created_at", ("created_at",)),
    ):
        assert name in idx_names


def test_migration_idempotent_when_table_prefilled_by_create_all(disposable_sqlite_billing_stamped):
    """Simulates production where create_all ran before Alembic 0003."""
    url, engine = disposable_sqlite_billing_stamped
    Session = sessionmaker(bind=engine)
    db = Session()
    try:
        db.add(
            Tenant(
                tenant_uid="uid-preexisting",
                name="Preexisting Co",
                owner_name="Owner",
                email="pre@example.com",
                is_active=True,
                subscription_status="trial",
            )
        )
        db.commit()
        tenant_id = db.query(Tenant).one().id
    finally:
        db.close()

    Base.metadata.create_all(
        bind=engine,
        tables=[ComplimentaryAccessGrant.__table__],
    )
    Session = sessionmaker(bind=engine)
    db = Session()
    try:
        db.add(
            ComplimentaryAccessGrant(
                tenant_id=tenant_id,
                plan="pro",
                reason="support",
                note="pre-alembic row",
            )
        )
        db.commit()
        grant_id = db.query(ComplimentaryAccessGrant).one().id
    finally:
        db.close()

    cfg = _alembic_cfg(url)
    command.upgrade(cfg, "head")
    command.upgrade(cfg, "head")

    db = Session()
    try:
        row = db.query(ComplimentaryAccessGrant).filter_by(id=grant_id).one()
        assert row.note == "pre-alembic row"
        assert db.query(ComplimentaryAccessGrant).count() == 1
    finally:
        db.close()


def test_downgrade_drops_table_only(disposable_sqlite_tenants_only):
    url, engine = disposable_sqlite_tenants_only
    cfg = _alembic_cfg(url)
    command.upgrade(cfg, "head")
    assert inspect(engine).has_table("complimentary_access_grants")
    command.downgrade(cfg, "0002_billing_subscriptions")
    assert not inspect(engine).has_table("complimentary_access_grants")