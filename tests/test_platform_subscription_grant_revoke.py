"""Platform Owner manual subscription grant/revoke (Batch E.1)."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from unittest.mock import patch

os.environ.setdefault("PLATFORM_OWNER_USERNAMES", "owner_test")
os.environ.setdefault("PLATFORM_OWNER_EMAILS", "email-owner@example.com")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.main  # noqa: F401
from app import auth as auth_mod
from app.billing.models import BillingLog, ComplimentaryAccessGrant, Subscription, SubscriptionPayment
from app.billing import service as billing_service
from app.database import Base, get_db
from app.enterprise_models import AuditLog, Branch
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
    with TestClient(app, raise_server_exceptions=False) as c:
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
                email="alice@alpha.example.com",
                is_active=True,
                subscription_status="trial",
                trial_ends_at=datetime.utcnow() + timedelta(days=7),
            )
            t_b = Tenant(
                tenant_uid="ten-b",
                name="Beta Shop",
                owner_name="Bob",
                email="bob@beta.example.com",
                is_active=True,
                subscription_status="expired",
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
                full_name="Alpha Admin",
                password_hash=auth_mod.get_password_hash("AlphaPass1"),
                role="admin",
                is_active=True,
                tenant_id=t_a.id,
            )
            db.add_all([owner, admin_a])
            db.flush()

            db.add_all(
                [
                    Branch(
                        tenant_id=t_a.id,
                        name="Alpha Main",
                        code="A1",
                        address="1 Alpha St",
                        is_active=True,
                        is_default=True,
                        manager_user_id=admin_a.id,
                    ),
                    Branch(
                        tenant_id=t_b.id,
                        name="Beta Main",
                        code="B1",
                        address="2 Beta Ave",
                        is_active=True,
                        is_default=True,
                        manager_user_id=admin_a.id,
                    ),
                ]
            )
            db.add(
                Subscription(
                    tenant_id=t_a.id,
                    plan="starter",
                    status="trial",
                    trial_start=datetime.utcnow(),
                    trial_end=datetime.utcnow() + timedelta(days=7),
                )
            )
            db.add(
                Subscription(
                    tenant_id=t_b.id,
                    plan="business",
                    status="expired",
                    subscription_end=datetime.utcnow() - timedelta(days=3),
                )
            )
            db.commit()
            c.tenant_a_id = t_a.id
            c.tenant_b_id = t_b.id
        finally:
            db.close()
        yield c
    app.dependency_overrides.clear()


def _login(client: TestClient, email: str, password: str) -> str:
    r = client.post("/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _owner_headers(client: TestClient) -> dict:
    return {"Authorization": "Bearer " + _login(client, "email-owner@example.com", "OwnerPass1")}


def _admin_a_headers(client: TestClient) -> dict:
    return {
        "Authorization": "Bearer "
        + _login(client, "admin@alpha.example.com", "AlphaPass1")
    }


def _open_db():
    gen = app.dependency_overrides[get_db]()
    db = next(gen)
    return db, gen


def test_manual_active_grant_succeeds(client: TestClient):
    h = _owner_headers(client)
    tid = client.tenant_b_id
    r = client.post(
        f"/api/platform/tenants/{tid}/subscription/grant",
        headers=h,
        json={
            "plan": "pro",
            "billing_cycle": "monthly",
            "grant_mode": "active",
            "duration_days": 45,
            "note": "Manual comp for partner",
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    sub = body["subscription"]
    assert sub["effective_status"] == "active"
    assert sub["access_allowed"] is True
    assert sub["plan"] == "pro"
    assert sub["entitlement_source"] == "paid"


def test_manual_trial_grant_succeeds(client: TestClient):
    h = _owner_headers(client)
    tid = client.tenant_b_id
    r = client.post(
        f"/api/platform/tenants/{tid}/subscription/grant",
        headers=h,
        json={"plan": "pro", "grant_mode": "trial", "trial_days": 21},
    )
    assert r.status_code == 200, r.text
    sub = r.json()["subscription"]
    assert sub["effective_status"] == "trial"
    assert sub["access_allowed"] is True
    assert sub["entitlement_source"] == "trial"
    assert sub["effective_plan"] == "pro"


def test_manual_grant_creates_billing_log(client: TestClient):
    h = _owner_headers(client)
    tid = client.tenant_a_id
    r = client.post(
        f"/api/platform/tenants/{tid}/subscription/grant",
        headers=h,
        json={"plan": "business", "grant_mode": "active", "duration_days": 30},
    )
    assert r.status_code == 200, r.text
    db, gen = _open_db()
    try:
        log = (
            db.query(BillingLog)
            .filter(
                BillingLog.tenant_id == tid,
                BillingLog.event_type == "platform_grant_subscription",
            )
            .order_by(BillingLog.id.desc())
            .first()
        )
        assert log is not None
        assert "business" in (log.description or "").lower()
    finally:
        try:
            next(gen)
        except StopIteration:
            pass


def test_manual_grant_creates_one_platform_audit(client: TestClient):
    h = _owner_headers(client)
    tid = client.tenant_b_id
    r = client.post(
        f"/api/platform/tenants/{tid}/subscription/grant",
        headers=h,
        json={"plan": "starter", "grant_mode": "trial", "trial_days": 10},
    )
    assert r.status_code == 200, r.text

    db, gen = _open_db()
    try:
        audits = (
            db.query(AuditLog)
            .filter(
                AuditLog.tenant_id == tid,
                AuditLog.action == "platform.subscription.grant",
            )
            .all()
        )
        assert len(audits) == 1
        entry = audits[0]
        payload = json.loads(entry.new_value or "{}")
        assert payload["tenant_id"] == tid
        assert payload["grant_mode"] == "trial"
        assert payload["plan"] == "starter"
        assert payload["trial_days"] == 10
        assert "payment" not in (entry.action or "").lower()
    finally:
        try:
            next(gen)
        except StopIteration:
            pass


def test_manual_grant_does_not_create_subscription_payment(client: TestClient):
    h = _owner_headers(client)
    tid = client.tenant_b_id
    db, gen = _open_db()
    try:
        before = (
            db.query(func.count(SubscriptionPayment.id))
            .filter(SubscriptionPayment.tenant_id == tid)
            .scalar()
            or 0
        )
    finally:
        try:
            next(gen)
        except StopIteration:
            pass

    r = client.post(
        f"/api/platform/tenants/{tid}/subscription/grant",
        headers=h,
        json={"plan": "pro", "grant_mode": "active", "duration_days": 30},
    )
    assert r.status_code == 200, r.text

    db, gen = _open_db()
    try:
        after = (
            db.query(func.count(SubscriptionPayment.id))
            .filter(SubscriptionPayment.tenant_id == tid)
            .scalar()
            or 0
        )
        assert after == before == 0
    finally:
        try:
            next(gen)
        except StopIteration:
            pass


def test_subscription_revoke_suspends_record(client: TestClient):
    h = _owner_headers(client)
    tid = client.tenant_a_id
    grant = client.post(
        f"/api/platform/tenants/{tid}/subscription/grant",
        headers=h,
        json={"plan": "pro", "grant_mode": "active", "duration_days": 30},
    )
    assert grant.status_code == 200, grant.text

    r = client.post(
        f"/api/platform/tenants/{tid}/subscription/revoke",
        headers=h,
        json={"reason": "Test revoke"},
    )
    assert r.status_code == 200, r.text
    sub = r.json()["subscription"]
    assert sub["status"] == "suspended"
    assert sub["effective_status"] == "suspended"
    assert sub["access_allowed"] is False


def test_revoke_does_not_delete_complimentary_grant(client: TestClient):
    h = _owner_headers(client)
    tid = client.tenant_b_id
    comp = client.post(
        "/api/platform/complimentary-grants",
        headers=h,
        json={
            "tenant_id": tid,
            "plan": "pro",
            "reason": "demo",
            "permanent": True,
        },
    )
    assert comp.status_code == 200, comp.text
    grant_id = comp.json()["grant"]["id"]

    active = client.post(
        f"/api/platform/tenants/{tid}/subscription/grant",
        headers=h,
        json={"plan": "business", "grant_mode": "active", "duration_days": 14},
    )
    assert active.status_code == 200

    r = client.post(
        f"/api/platform/tenants/{tid}/subscription/revoke",
        headers=h,
        json={"reason": "Suspend paid row only"},
    )
    assert r.status_code == 200, r.text
    sub = r.json()["subscription"]
    assert sub["status"] == "suspended"
    assert sub["effective_status"] == "complimentary"
    assert sub["access_allowed"] is True
    assert sub["entitlement_source"] == "complimentary"

    db, gen = _open_db()
    try:
        g = db.query(ComplimentaryAccessGrant).filter_by(id=grant_id).one()
        assert g.revoked_at is None
    finally:
        try:
            next(gen)
        except StopIteration:
            pass


def test_grant_does_not_modify_complimentary_grant(client: TestClient):
    h = _owner_headers(client)
    tid = client.tenant_b_id
    comp = client.post(
        "/api/platform/complimentary-grants",
        headers=h,
        json={
            "tenant_id": tid,
            "plan": "pro",
            "reason": "support",
            "duration_days": 30,
        },
    )
    assert comp.status_code == 200
    grant_id = comp.json()["grant"]["id"]

    db, gen = _open_db()
    try:
        before = db.query(ComplimentaryAccessGrant).filter_by(id=grant_id).one()
        ends_before = before.ends_at
        plan_before = before.plan
        revoked_before = before.revoked_at
    finally:
        try:
            next(gen)
        except StopIteration:
            pass

    r = client.post(
        f"/api/platform/tenants/{tid}/subscription/grant",
        headers=h,
        json={"plan": "business", "grant_mode": "active", "duration_days": 60},
    )
    assert r.status_code == 200, r.text
    assert r.json()["subscription"]["effective_status"] == "complimentary"

    db, gen = _open_db()
    try:
        after = db.query(ComplimentaryAccessGrant).filter_by(id=grant_id).one()
        assert after.revoked_at == revoked_before
        assert after.plan == plan_before
        if ends_before:
            assert after.ends_at == ends_before
    finally:
        try:
            next(gen)
        except StopIteration:
            pass


def test_tenant_admin_cannot_grant_or_revoke(client: TestClient):
    h = _admin_a_headers(client)
    tid = client.tenant_a_id
    g = client.post(
        f"/api/platform/tenants/{tid}/subscription/grant",
        headers=h,
        json={"plan": "pro", "grant_mode": "active", "duration_days": 30},
    )
    assert g.status_code == 403
    rv = client.post(
        f"/api/platform/tenants/{tid}/subscription/revoke",
        headers=h,
        json={},
    )
    assert rv.status_code == 403


def test_unauthenticated_cannot_grant_or_revoke(client: TestClient):
    tid = client.tenant_a_id
    g = client.post(
        f"/api/platform/tenants/{tid}/subscription/grant",
        json={"plan": "pro", "grant_mode": "active", "duration_days": 30},
    )
    assert g.status_code == 401
    rv = client.post(f"/api/platform/tenants/{tid}/subscription/revoke", json={})
    assert rv.status_code == 401


def test_failed_grant_audit_rolls_back_subscription(client: TestClient, monkeypatch):
    from app import platform_routes

    def _boom(*_a, **_k):
        raise RuntimeError("audit write failed")

    monkeypatch.setattr(platform_routes, "_platform_audit", _boom)

    h = _owner_headers(client)
    tid = client.tenant_b_id
    db, gen = _open_db()
    try:
        sub_before = db.query(Subscription).filter_by(tenant_id=tid).one()
        status_before = sub_before.status
        plan_before = sub_before.plan
    finally:
        try:
            next(gen)
        except StopIteration:
            pass

    with patch("app.billing.service.sync_subscription_firestore") as fs_mock:
        with patch("app.platform_routes.run_in_background") as bg_mock:
            r = client.post(
                f"/api/platform/tenants/{tid}/subscription/grant",
                headers=h,
                json={"plan": "pro", "grant_mode": "active", "duration_days": 30},
            )
    assert r.status_code == 500
    fs_mock.assert_not_called()
    bg_mock.assert_not_called()

    db, gen = _open_db()
    try:
        sub_after = db.query(Subscription).filter_by(tenant_id=tid).one()
        assert sub_after.status == status_before
        assert sub_after.plan == plan_before
        n_audit = (
            db.query(func.count(AuditLog.id))
            .filter(
                AuditLog.tenant_id == tid,
                AuditLog.action == "platform.subscription.grant",
            )
            .scalar()
            or 0
        )
        assert n_audit == 0
        n_log = (
            db.query(func.count(BillingLog.id))
            .filter(
                BillingLog.tenant_id == tid,
                BillingLog.event_type == "platform_grant_subscription",
            )
            .scalar()
            or 0
        )
        assert n_log == 0
    finally:
        try:
            next(gen)
        except StopIteration:
            pass


def test_platform_grant_commits_before_firestore(client: TestClient):
    """HTTP grant must not sync Firestore until after PostgreSQL commit."""
    h = _owner_headers(client)
    tid = client.tenant_b_id
    order: list[str] = []
    orig_commit = Session.commit

    def track_commit(self):
        order.append("commit")
        return orig_commit(self)

    def run_now(_name, fn, *args, **kwargs):
        order.append("background_scheduled")
        fn(*args, **kwargs)

    with patch.object(Session, "commit", track_commit):
        with patch(
            "app.billing.service.sync_subscription_firestore",
            side_effect=lambda *_a, **_k: order.append("firestore"),
        ):
            with patch("app.platform_routes.run_in_background", side_effect=run_now):
                with patch.object(
                    billing_service,
                    "_sync_tenant_and_firestore",
                    wraps=billing_service._sync_tenant_and_firestore,
                ) as inline_sync:
                    r = client.post(
                        f"/api/platform/tenants/{tid}/subscription/grant",
                        headers=h,
                        json={
                            "plan": "pro",
                            "grant_mode": "active",
                            "duration_days": 30,
                        },
                    )
    assert r.status_code == 200, r.text
    inline_grant_calls = [
        c for c in inline_sync.call_args_list if c.kwargs.get("sync_firestore") is False
    ]
    assert inline_grant_calls, "grant path must suppress inline Firestore"
    assert "commit" in order
    assert "firestore" in order
    assert order.index("commit") < order.index("firestore")
    assert order.index("commit") < order.index("background_scheduled")


def test_platform_grant_commit_failure_skips_firestore_and_background(
    client: TestClient,
):
    h = _owner_headers(client)
    tid = client.tenant_b_id
    with patch("app.billing.service.sync_subscription_firestore") as fs_mock:
        with patch("app.platform_routes.run_in_background") as bg_mock:
            with patch(
                "sqlalchemy.orm.session.Session.commit",
                side_effect=RuntimeError("simulated commit failure"),
            ):
                r = client.post(
                    f"/api/platform/tenants/{tid}/subscription/grant",
                    headers=h,
                    json={"plan": "business", "grant_mode": "active", "duration_days": 14},
                )
    assert r.status_code == 500
    fs_mock.assert_not_called()
    bg_mock.assert_not_called()


def test_platform_grant_service_defaults_sync_firestore_before_commit(client: TestClient):
    """Direct service callers keep pre-E.1.1 inline Firestore behaviour."""
    db, gen = _open_db()
    try:
        tenant = db.query(Tenant).filter_by(id=client.tenant_b_id).one()
        with patch("app.billing.service.sync_subscription_firestore") as fs_mock:
            billing_service.platform_grant_subscription(
                db,
                tenant,
                plan="starter",
                grant_mode="trial",
                trial_days=7,
            )
        fs_mock.assert_called_once()
    finally:
        try:
            next(gen)
        except StopIteration:
            pass