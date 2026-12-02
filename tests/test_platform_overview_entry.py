"""E.1.2: Platform Owner entry on /overview and subscription discoverability markers."""
from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("PLATFORM_OWNER_USERNAMES", "owner_test")
os.environ.setdefault("PLATFORM_OWNER_EMAILS", "email-owner@example.com")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.main  # noqa: F401
from app import auth as auth_mod
from app.database import Base, get_db
from app.enterprise_models import Branch
from app.main import app
from app.models import User
from app.quotation_models import Tenant


@pytest.fixture()
def client():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(
        bind=engine, autoflush=False, autocommit=False, future=True
    )

    def _override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as c:
        db = TestingSession()
        try:
            t_owner = Tenant(
                tenant_uid="ten-owner",
                name="Owner Co",
                owner_name="Owner",
                email="email-owner@example.com",
                is_active=True,
                subscription_status="active",
            )
            t_shop = Tenant(
                tenant_uid="ten-shop",
                name="Shop Co",
                owner_name="Alice",
                email="alice@shop.example.com",
                is_active=True,
                subscription_status="trial",
            )
            db.add_all([t_owner, t_shop])
            db.flush()
            owner = User(
                username="owner_test",
                email="email-owner@example.com",
                full_name="Platform Owner",
                password_hash=auth_mod.get_password_hash("OwnerPass1"),
                role="admin",
                is_active=True,
                tenant_id=t_owner.id,
            )
            admin_shop = User(
                username="shop_admin",
                email="admin@shop.example.com",
                full_name="Shop Admin",
                password_hash=auth_mod.get_password_hash("ShopPass1"),
                role="admin",
                is_active=True,
                tenant_id=t_shop.id,
            )
            db.add_all([owner, admin_shop])
            db.flush()
            db.add(
                Branch(
                    tenant_id=t_shop.id,
                    name="Main",
                    code="M1",
                    is_active=True,
                    is_default=True,
                    manager_user_id=admin_shop.id,
                )
            )
            db.commit()
        finally:
            db.close()
        yield c
    app.dependency_overrides.clear()


def _login(client: TestClient, email: str, password: str) -> str:
    r = client.post("/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def test_overview_html_includes_hidden_platform_owner_entry(client: TestClient):
    _login(client, "email-owner@example.com", "OwnerPass1")
    r = client.get("/overview")
    assert r.status_code == 200, r.text
    html = r.text
    assert 'id="ov-platform-owner"' in html
    assert "overview-quick-action--platform" in html
    assert "/platform/tenants" in html
    assert "Platform Owner" in html
    assert 'id="ov-platform-owner"' in html and "hidden" in html


def test_platform_access_true_for_owner(client: TestClient):
    h = {"Authorization": "Bearer " + _login(client, "email-owner@example.com", "OwnerPass1")}
    r = client.get("/api/platform/access", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["is_platform_owner"] is True


def test_platform_access_false_for_regular_admin(client: TestClient):
    h = {"Authorization": "Bearer " + _login(client, "admin@shop.example.com", "ShopPass1")}
    r = client.get("/api/platform/access", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["is_platform_owner"] is False


def test_overview_still_loads_when_access_unauthenticated(client: TestClient):
    assert client.get("/overview").status_code == 200


def test_subscriptions_js_reuses_grant_revoke_flow():
    js = Path("static/js/platform-tenants.js").read_text(encoding="utf-8")
    assert "function renderSubscriptionActionsCell" in js
    assert "js-grant-sub" in js
    assert "js-revoke-sub" in js
    start = js.find("function renderSubscriptionsTable")
    assert start >= 0
    chunk = js[start : start + 2200]
    assert "renderSubscriptionActionsCell(r)" in chunk
    assert "bindGrantRevokeButtons(body)" in chunk
    assert "openGrantModal" in js
    assert "buildGrantConfirmMessage" in js
    assert "buildRevokeConfirmMessage" in js


def test_overview_js_uses_platform_access_api():
    js = Path("static/js/overview.js").read_text(encoding="utf-8")
    assert "/api/platform/access" in js
    assert "is_platform_owner" in js
    assert "ov-platform-owner" in js