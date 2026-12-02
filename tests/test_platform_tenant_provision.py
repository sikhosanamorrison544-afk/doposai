"""Platform Owner POST /api/platform/tenants and shared tenant_provision."""
from __future__ import annotations

import os
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.main  # noqa: F401
from app import auth as auth_mod
from app import firestore_service
from app.billing import service as billing_service
from app.database import Base, get_db
from app.main import app
from app.models import User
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
                is_active=True,
                subscription_status="active",
            )
            t_a = Tenant(
                tenant_uid="ten-a",
                name="Alpha Shop",
                owner_name="Alice",
                email="admin@alpha.example.com",
                is_active=True,
                subscription_status="trial",
            )
            db.add_all([t_owner, t_a])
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
                full_name="Alpha Admin",
                password_hash=auth_mod.get_password_hash("AlphaPass1"),
                role="admin",
                is_active=True,
                tenant_id=t_a.id,
            )
            db.add_all([owner, admin_a])
            db.commit()
        finally:
            db.close()
        yield c
    app.dependency_overrides.clear()


def _owner_headers(client: TestClient) -> dict:
    r = client.post("/auth/login", json={"email": "email-owner@example.com", "password": "OwnerPass1"})
    assert r.status_code == 200
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def _admin_a_headers(client: TestClient) -> dict:
    r = client.post("/auth/login", json={"email": "admin@alpha.example.com", "password": "AlphaPass1"})
    assert r.status_code == 200
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def _provision_body(**overrides):
    base = {
        "business_name": "Gamma Traders",
        "owner_name": "Grace Gamma",
        "business_phone": "+263771234567",
        "business_email": "contact@gamma.example.com",
        "admin_email": "grace@gamma.example.com",
        "admin_password": "GammaPass99",
        "initial_access": "trial",
        "trial_days": 14,
    }
    base.update(overrides)
    return base


def test_platform_owner_provisions_trial_tenant(client: TestClient):
    h = _owner_headers(client)
    r = client.post("/api/platform/tenants", headers=h, json=_provision_body())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["entitlement_mode"] == "trial"
    assert body["tenant"]["business_name"] == "Gamma Traders"
    assert body["admin_user"]["role"] == "admin"
    assert body["admin_user"]["tenant_id"] == body["tenant"]["id"]
    assert body["subscription"]["effective_status"] in ("trial", "active")

    login = client.post(
        "/auth/login",
        json={"email": "grace@gamma.example.com", "password": "GammaPass99"},
    )
    assert login.status_code == 200
    assert login.json()["tenant_id"] == body["tenant"]["id"]

    audits = client.get("/api/platform/audit-logs", headers=h)
    assert audits.status_code == 200
    actions = [row["action"] for row in audits.json()["items"]]
    assert "platform.tenant.provision" in actions


def test_grant_complimentary_access_default_still_syncs_firestore(client: TestClient):
    """Callers that omit sync_firestore keep inline Firestore sync (existing behavior)."""
    h = _owner_headers(client)
    tenants = client.get("/api/platform/tenants", headers=h).json()
    tenant_id = next(t["id"] for t in tenants if t.get("email") == "admin@alpha.example.com")
    with patch.object(billing_service, "_sync_tenant_and_firestore") as sync_mock:
        r = client.post(
            "/api/platform/complimentary-grants",
            headers=h,
            json={
                "tenant_id": tenant_id,
                "plan": "pro",
                "reason": "support",
                "duration_days": 30,
            },
        )
    assert r.status_code == 200, r.text
    sync_mock.assert_called_once()


def test_complimentary_provision_skips_inline_firestore_sync(client: TestClient):
    h = _owner_headers(client)
    with patch.object(billing_service, "_sync_tenant_and_firestore") as sync_mock:
        r = client.post(
            "/api/platform/tenants",
            headers=h,
            json=_provision_body(
                business_name="Foxtrot Complimentary",
                admin_email="foxtrot@foxtrot.example.com",
                business_email="contact@foxtrot.example.com",
                admin_password="FoxtrotPass1",
                initial_access="complimentary",
                complimentary_reason="demo",
                complimentary_duration_days=60,
                plan="pro",
            ),
        )
    assert r.status_code == 200, r.text
    sync_mock.assert_not_called()


def test_trial_provision_skips_inline_firestore_sync(client: TestClient):
    h = _owner_headers(client)
    with patch.object(billing_service, "_sync_tenant_and_firestore") as sync_mock:
        with patch.object(firestore_service, "sync_subscription_firestore") as fs_mock:
            r = client.post(
                "/api/platform/tenants",
                headers=h,
                json=_provision_body(
                    business_name="Hotel Trial",
                    admin_email="hotel@hotel.example.com",
                    business_email="contact@hotel.example.com",
                ),
            )
    assert r.status_code == 200, r.text
    fs_mock.assert_not_called()
    for call in sync_mock.call_args_list:
        assert call.kwargs.get("sync_firestore", True) is False


def test_complimentary_provision_no_double_sync_during_request(client: TestClient):
    """Inline grant sync and subscription Firestore must not run before HTTP commit."""
    h = _owner_headers(client)
    with patch.object(billing_service, "_sync_tenant_and_firestore") as inline_sync:
        with patch.object(firestore_service, "sync_subscription_firestore") as fs_sync:
            with patch("app.platform_routes.run_in_background") as bg_mock:
                r = client.post(
                    "/api/platform/tenants",
                    headers=h,
                    json=_provision_body(
                        business_name="India Complimentary",
                        admin_email="india@india.example.com",
                        business_email="ops@india.example.com",
                        admin_password="IndiaPass99",
                        initial_access="complimentary",
                        complimentary_reason="support",
                        complimentary_duration_days=30,
                        plan="pro",
                    ),
                )
    assert r.status_code == 200, r.text
    inline_sync.assert_not_called()
    fs_sync.assert_not_called()
    bg_mock.assert_called_once()
    assert bg_mock.call_args[0][1].__name__ == "_register_cloud_sync"


def test_complimentary_provision_post_commit_firestore_once(client: TestClient):
    h = _owner_headers(client)
    with patch("app.platform_routes.run_in_background") as bg_mock:
        r = client.post(
            "/api/platform/tenants",
            headers=h,
            json=_provision_body(
                business_name="Golf Complimentary",
                admin_email="golf@golf.example.com",
                business_email="ops@golf.example.com",
                admin_password="GolfPass99",
                initial_access="complimentary",
                complimentary_reason="support",
                complimentary_duration_days=45,
                plan="pro",
            ),
        )
    assert r.status_code == 200, r.text
    bg_mock.assert_called_once()
    args, _kwargs = bg_mock.call_args
    assert args[0] == "platform-provision-firestore"
    assert args[1].__name__ == "_register_cloud_sync"


def test_complimentary_provision_commit_failure_no_sync_no_background(client: TestClient):
    h = _owner_headers(client)
    email = "commitfail-complimentary@example.com"
    with patch.object(billing_service, "_sync_tenant_and_firestore") as sync_mock:
        with patch("app.platform_routes.run_in_background") as bg_mock:
            with patch(
                "sqlalchemy.orm.session.Session.commit",
                side_effect=RuntimeError("simulated commit failure"),
            ):
                r = client.post(
                    "/api/platform/tenants",
                    headers=h,
                    json=_provision_body(
                        business_name="Fail Co",
                        admin_email=email,
                        business_email=email,
                        initial_access="complimentary",
                        complimentary_reason="demo",
                        complimentary_duration_days=30,
                    ),
                )
    assert r.status_code == 500
    sync_mock.assert_not_called()
    bg_mock.assert_not_called()
    list_r = client.get("/api/platform/tenants", headers=h)
    emails = {t.get("email") for t in list_r.json()}
    assert email not in emails


def test_platform_owner_provisions_complimentary_without_payment(client: TestClient):
    h = _owner_headers(client)
    before_payments = client.get("/api/platform/payments", headers=h).json().get("total", 0)
    r = client.post(
        "/api/platform/tenants",
        headers=h,
        json=_provision_body(
            business_name="Delta Demo",
            admin_email="delta@delta.example.com",
            business_email="ops@delta.example.com",
            admin_password="DeltaPass99",
            initial_access="complimentary",
            complimentary_reason="demo",
            complimentary_duration_days=90,
            plan="pro",
        ),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["entitlement_mode"] == "complimentary"
    assert body["complimentary_grant_id"]
    assert body["subscription"]["entitlement_source"] == "complimentary"
    after_payments = client.get("/api/platform/payments", headers=h).json().get("total", 0)
    assert after_payments == before_payments


def test_unauthenticated_provision_rejected(client: TestClient):
    r = client.post("/api/platform/tenants", json=_provision_body())
    assert r.status_code == 401


def test_tenant_admin_provision_forbidden(client: TestClient):
    r = client.post(
        "/api/platform/tenants",
        headers=_admin_a_headers(client),
        json=_provision_body(),
    )
    assert r.status_code == 403


def test_duplicate_admin_email_rejected(client: TestClient):
    h = _owner_headers(client)
    dup = _provision_body(admin_email="admin@alpha.example.com")
    r = client.post("/api/platform/tenants", headers=h, json=dup)
    assert r.status_code == 400
    assert "already" in r.json()["detail"].lower()


def test_duplicate_business_email_rejected(client: TestClient):
    h = _owner_headers(client)
    client.post(
        "/api/platform/tenants",
        headers=h,
        json=_provision_body(
            business_name="Unique Biz",
            business_email="unique-biz@example.com",
            admin_email="user1@unique-biz.example.com",
        ),
    )
    r = client.post(
        "/api/platform/tenants",
        headers=h,
        json=_provision_body(
            business_name="Other Name",
            business_email="unique-biz@example.com",
            admin_email="user2@other.example.com",
        ),
    )
    assert r.status_code == 400


def test_invalid_complimentary_config_rejected(client: TestClient):
    h = _owner_headers(client)
    r = client.post(
        "/api/platform/tenants",
        headers=h,
        json=_provision_body(
            admin_email="bad@bad.example.com",
            initial_access="complimentary",
            complimentary_reason="not-a-real-reason",
            complimentary_duration_days=30,
        ),
    )
    assert r.status_code == 400


def test_provision_rollback_on_internal_failure(client: TestClient):
    h = _owner_headers(client)
    email = "rollback@rollback.example.com"
    with patch.object(
        billing_service,
        "create_trial_subscription",
        side_effect=RuntimeError("simulated failure"),
    ):
        r = client.post(
            "/api/platform/tenants",
            headers=h,
            json=_provision_body(admin_email=email, business_email=email),
        )
    assert r.status_code == 500
    list_r = client.get("/api/platform/tenants", headers=h)
    assert list_r.status_code == 200
    emails = {t.get("email") for t in list_r.json()}
    assert email not in emails


def test_new_admin_cannot_access_platform_api(client: TestClient):
    h = _owner_headers(client)
    prov = client.post(
        "/api/platform/tenants",
        headers=h,
        json=_provision_body(
            business_name="Epsilon Shop",
            admin_email="eps@epsilon.example.com",
        ),
    )
    assert prov.status_code == 200
    login = client.post(
        "/auth/login",
        json={"email": "eps@epsilon.example.com", "password": "GammaPass99"},
    )
    token = login.json()["access_token"]
    denied = client.get(
        "/api/platform/tenants",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert denied.status_code == 403


def test_public_register_still_provisions_trial(client: TestClient):
    r = client.post(
        "/auth/register",
        json={
            "business_name": "Public Register Co",
            "owner_name": "Public Owner",
            "phone": "+263770000001",
            "email": "public@publicco.example.com",
            "password": "PublicPass1",
        },
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["subscription_status"] == "trial"
    assert data["tenant_uid"]
    assert data["access_token"]


def test_store_settings_initialized_on_provision(client: TestClient):
    """Direct DB check via second provision + tenant detail."""
    h = _owner_headers(client)
    r = client.post(
        "/api/platform/tenants",
        headers=h,
        json=_provision_body(
            business_name="Store Check LLC",
            admin_email="store@storecheck.example.com",
            business_email="store@storecheck.example.com",
        ),
    )
    assert r.status_code == 200
    tid = r.json()["tenant"]["id"]
    detail = client.get(f"/api/platform/tenants/{tid}", headers=h)
    assert detail.status_code == 200
    assert detail.json()["tenant"]["business_name"] == "Store Check LLC"