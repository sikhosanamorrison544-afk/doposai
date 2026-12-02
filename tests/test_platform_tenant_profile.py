"""Platform Owner PATCH /api/platform/tenants/{tenant_id} profile updates."""
from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.main  # noqa: F401
from app import auth as auth_mod
from app.database import Base, get_db
from app.main import app
from app.models import StoreSettings, User
from app.quotation_models import Tenant

os.environ.setdefault("PLATFORM_OWNER_USERNAMES", "owner_test")
os.environ.setdefault("PLATFORM_OWNER_EMAILS", "email-owner@example.com")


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
                phone="+26377000001",
                is_active=True,
                subscription_status="active",
            )
            t_a = Tenant(
                tenant_uid="ten-a",
                name="Alpha Shop",
                owner_name="Alice",
                email="contact@alpha.example.com",
                phone="+26377010001",
                is_active=True,
                subscription_status="trial",
            )
            t_b = Tenant(
                tenant_uid="ten-b",
                name="Beta Shop",
                owner_name="Bob",
                email="contact@beta.example.com",
                phone="+26377020001",
                is_active=True,
                subscription_status="trial",
            )
            db.add_all([t_owner, t_a, t_b])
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
            admin_a = User(
                username="alpha_admin",
                email="admin@alpha.example.com",
                full_name="Alice",
                password_hash=auth_mod.get_password_hash("AlphaPass1"),
                role="admin",
                is_active=True,
                tenant_id=t_a.id,
            )
            db.add_all([owner, admin_a])
            db.add(
                StoreSettings(
                    tenant_id=t_a.id,
                    store_name="Alpha Shop",
                    store_phone="+26377010001",
                )
            )
            db.commit()
        finally:
            db.close()
        yield c
    app.dependency_overrides.clear()


def _owner_headers(client: TestClient) -> dict:
    r = client.post(
        "/auth/login",
        json={"email": "email-owner@example.com", "password": "OwnerPass1"},
    )
    assert r.status_code == 200
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def _admin_a_headers(client: TestClient) -> dict:
    r = client.post(
        "/auth/login",
        json={"email": "admin@alpha.example.com", "password": "AlphaPass1"},
    )
    assert r.status_code == 200
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def test_platform_owner_updates_profile(client: TestClient):
    h = _owner_headers(client)
    r = client.patch(
        "/api/platform/tenants/2",
        headers=h,
        json={
            "name": "Alpha Trading",
            "owner_name": "Alice Admin",
            "phone": "+26377019999",
            "email": "sales@alpha.example.com",
        },
    )
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True
    assert data["tenant"]["business_name"] == "Alpha Trading"
    assert data["tenant"]["email"] == "sales@alpha.example.com"

    detail = client.get("/api/platform/tenants/2", headers=h)
    assert detail.json()["tenant"]["business_name"] == "Alpha Trading"


def test_missing_tenant_returns_404(client: TestClient):
    h = _owner_headers(client)
    r = client.patch("/api/platform/tenants/9999", headers=h, json={"name": "Missing Shop"})
    assert r.status_code == 404


def test_invalid_email_rejected(client: TestClient):
    h = _owner_headers(client)
    r = client.patch(
        "/api/platform/tenants/2",
        headers=h,
        json={"email": "not-an-email"},
    )
    assert r.status_code == 422


def test_invalid_name_length_rejected(client: TestClient):
    h = _owner_headers(client)
    r = client.patch("/api/platform/tenants/2", headers=h, json={"name": "A"})
    assert r.status_code == 422


def test_unknown_fields_rejected(client: TestClient):
    h = _owner_headers(client)
    r = client.patch(
        "/api/platform/tenants/2",
        headers=h,
        json={"name": "OK Name", "is_active": False},
    )
    assert r.status_code == 422


def test_duplicate_business_email_rejected(client: TestClient):
    h = _owner_headers(client)
    r = client.patch(
        "/api/platform/tenants/2",
        headers=h,
        json={"email": "contact@beta.example.com"},
    )
    assert r.status_code == 400
    assert "contact email" in r.json()["detail"].lower()


def test_tenant_admin_forbidden(client: TestClient):
    h = _admin_a_headers(client)
    r = client.patch(
        "/api/platform/tenants/2",
        headers=h,
        json={"name": "Hijacked"},
    )
    assert r.status_code == 403


def test_unauthenticated_forbidden(client: TestClient):
    r = client.patch("/api/platform/tenants/2", json={"name": "Hijacked"})
    assert r.status_code == 401


def test_admin_cannot_patch_other_tenant(client: TestClient):
    h = _admin_a_headers(client)
    r = client.patch(
        "/api/platform/tenants/3",
        headers=h,
        json={"name": "Other Tenant"},
    )
    assert r.status_code == 403


def test_audit_written_on_success(client: TestClient):
    h = _owner_headers(client)
    client.patch(
        "/api/platform/tenants/2",
        headers=h,
        json={"name": "Alpha Audited"},
    )
    logs = client.get("/api/platform/audit-logs", headers=h)
    assert logs.status_code == 200
    actions = [row["action"] for row in logs.json()["items"]]
    assert "platform.tenant.profile_update" in actions


def test_failed_update_leaves_data_unchanged(client: TestClient):
    h = _owner_headers(client)
    before = client.get("/api/platform/tenants/2", headers=h).json()["tenant"]
    r = client.patch(
        "/api/platform/tenants/2",
        headers=h,
        json={"name": "Alpha OK", "email": "contact@beta.example.com"},
    )
    assert r.status_code == 400
    after = client.get("/api/platform/tenants/2", headers=h).json()["tenant"]
    assert after["business_name"] == before["business_name"]
    assert after["email"] == before["email"]


def test_empty_patch_body_rejected(client: TestClient):
    h = _owner_headers(client)
    r = client.patch("/api/platform/tenants/2", headers=h, json={})
    assert r.status_code == 400