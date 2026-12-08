"""Regression: login/refresh/verify subscription_status includes complimentary grants.

Root cause fixed: ``_subscription_effective`` must pass ``db`` into
``effective_status`` so active ComplimentaryAccessGrant rows are evaluated.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from jose import jwt
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.main  # noqa: F401
from app import auth as auth_mod
from app.billing.models import ComplimentaryAccessGrant, Subscription
from app.billing import service as billing_service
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
            t_a = Tenant(
                tenant_uid="ten-login-a",
                name="Alpha Shop",
                owner_name="Alice",
                email="alice@alpha-login.example.com",
                is_active=True,
                subscription_status="expired",
            )
            t_b = Tenant(
                tenant_uid="ten-login-b",
                name="Beta Shop",
                owner_name="Bob",
                email="bob@beta-login.example.com",
                is_active=True,
                subscription_status="expired",
            )
            t_paid = Tenant(
                tenant_uid="ten-login-paid",
                name="Paid Shop",
                owner_name="Pat",
                email="pat@paid-login.example.com",
                is_active=True,
                subscription_status="active",
            )
            t_plain = Tenant(
                tenant_uid="ten-login-plain",
                name="Plain Shop",
                owner_name="Pam",
                email="pam@plain-login.example.com",
                is_active=True,
                subscription_status="trial",
                trial_ends_at=datetime.utcnow() + timedelta(days=10),
            )
            db.add_all([t_a, t_b, t_paid, t_plain])
            db.flush()

            admin_a = User(
                username="alpha_login_admin",
                email="admin@alpha-login.example.com",
                full_name="Alpha Admin",
                password_hash=auth_mod.get_password_hash("AlphaPass1"),
                role="admin",
                is_active=True,
                tenant_id=t_a.id,
            )
            admin_b = User(
                username="beta_login_admin",
                email="admin@beta-login.example.com",
                full_name="Beta Admin",
                password_hash=auth_mod.get_password_hash("BetaPass1"),
                role="admin",
                is_active=True,
                tenant_id=t_b.id,
            )
            admin_paid = User(
                username="paid_login_admin",
                email="admin@paid-login.example.com",
                full_name="Paid Admin",
                password_hash=auth_mod.get_password_hash("PaidPass1"),
                role="admin",
                is_active=True,
                tenant_id=t_paid.id,
            )
            admin_plain = User(
                username="plain_login_admin",
                email="admin@plain-login.example.com",
                full_name="Plain Admin",
                password_hash=auth_mod.get_password_hash("PlainPass1"),
                role="admin",
                is_active=True,
                tenant_id=t_plain.id,
            )
            db.add_all([admin_a, admin_b, admin_paid, admin_plain])
            db.flush()

            db.add_all(
                [
                    Branch(
                        tenant_id=t_a.id,
                        name="Alpha Main",
                        code="A1",
                        is_active=True,
                        is_default=True,
                        manager_user_id=admin_a.id,
                    ),
                    Branch(
                        tenant_id=t_b.id,
                        name="Beta Main",
                        code="B1",
                        is_active=True,
                        is_default=True,
                        manager_user_id=admin_b.id,
                    ),
                    Branch(
                        tenant_id=t_paid.id,
                        name="Paid Main",
                        code="P1",
                        is_active=True,
                        is_default=True,
                        manager_user_id=admin_paid.id,
                    ),
                    Branch(
                        tenant_id=t_plain.id,
                        name="Plain Main",
                        code="PL1",
                        is_active=True,
                        is_default=True,
                        manager_user_id=admin_plain.id,
                    ),
                    Subscription(
                        tenant_id=t_a.id,
                        plan="business",
                        status="expired",
                        subscription_end=datetime.utcnow() - timedelta(days=5),
                    ),
                    Subscription(
                        tenant_id=t_b.id,
                        plan="business",
                        status="expired",
                        subscription_end=datetime.utcnow() - timedelta(days=5),
                    ),
                    Subscription(
                        tenant_id=t_paid.id,
                        plan="pro",
                        status="active",
                        subscription_start=datetime.utcnow() - timedelta(days=2),
                        subscription_end=datetime.utcnow() + timedelta(days=28),
                    ),
                    Subscription(
                        tenant_id=t_plain.id,
                        plan="starter",
                        status="trial",
                        trial_start=datetime.utcnow(),
                        trial_end=datetime.utcnow() + timedelta(days=10),
                    ),
                ]
            )
            db.commit()
            c.tenant_a_id = t_a.id
            c.tenant_b_id = t_b.id
            c.tenant_paid_id = t_paid.id
            c.tenant_plain_id = t_plain.id
            c.TestingSession = TestingSession
        finally:
            db.close()
        yield c
    app.dependency_overrides.clear()


def _login(client: TestClient, email: str, password: str) -> dict:
    r = client.post("/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return r.json()


def _headers(token: str) -> dict:
    return {"Authorization": "Bearer " + token}


def _db(client: TestClient):
    return client.TestingSession()


def _grant(
    client: TestClient,
    tenant_id: int,
    *,
    permanent: bool = False,
    duration_days: int | None = None,
    expire_in_past: bool = False,
    revoked: bool = False,
) -> ComplimentaryAccessGrant:
    db = _db(client)
    try:
        tenant = db.query(Tenant).filter_by(id=tenant_id).one()
        # Service rejects ends_at in the past; create then rewrite for expiry tests.
        grant = billing_service.grant_complimentary_access(
            db,
            tenant,
            plan="pro",
            reason="support",
            note="login regression",
            ends_at=(
                None
                if permanent
                else datetime.utcnow() + timedelta(days=duration_days or 14)
            ),
            permanent=permanent,
            operator_username="test",
            sync_firestore=False,
        )
        if expire_in_past:
            grant.ends_at = datetime.utcnow() - timedelta(hours=2)
            db.commit()
            db.refresh(grant)
        if revoked:
            grant = billing_service.revoke_complimentary_grant(
                db, grant, reason="test revoke", operator_username="test"
            )
        return grant
    finally:
        db.close()


def test_permanent_complimentary_grant_at_login(client: TestClient):
    _grant(client, client.tenant_a_id, permanent=True)
    body = _login(client, "admin@alpha-login.example.com", "AlphaPass1")
    assert body["subscription_status"] == "complimentary"

    st = client.get("/api/subscriptions/status", headers=_headers(body["access_token"]))
    assert st.status_code == 200, st.text
    assert st.json()["effective_status"] == "complimentary"
    assert st.json()["access_allowed"] is True
    assert body["subscription_status"] == st.json()["effective_status"]


def test_time_limited_active_grant_at_login(client: TestClient):
    _grant(client, client.tenant_a_id, duration_days=14)
    body = _login(client, "admin@alpha-login.example.com", "AlphaPass1")
    assert body["subscription_status"] == "complimentary"

    st = client.get("/api/subscriptions/status", headers=_headers(body["access_token"]))
    assert st.status_code == 200
    assert st.json()["effective_status"] == "complimentary"
    assert st.json()["access_allowed"] is True
    assert body["subscription_status"] == st.json()["effective_status"]


def test_expired_grant_at_login(client: TestClient):
    _grant(client, client.tenant_a_id, expire_in_past=True)
    body = _login(client, "admin@alpha-login.example.com", "AlphaPass1")
    assert body["subscription_status"] != "complimentary"
    assert body["subscription_status"] in ("expired", "trial_expired")

    st = client.get("/api/subscriptions/status", headers=_headers(body["access_token"]))
    assert st.status_code == 200
    assert st.json()["effective_status"] == body["subscription_status"]
    assert st.json()["access_allowed"] is False


def test_revoked_grant_at_login(client: TestClient):
    _grant(client, client.tenant_a_id, permanent=True, revoked=True)
    body = _login(client, "admin@alpha-login.example.com", "AlphaPass1")
    assert body["subscription_status"] != "complimentary"
    assert body["subscription_status"] in ("expired", "trial_expired")

    st = client.get("/api/subscriptions/status", headers=_headers(body["access_token"]))
    assert st.json()["effective_status"] == body["subscription_status"]
    assert st.json()["access_allowed"] is False


def test_other_tenant_grant_does_not_affect_login(client: TestClient):
    _grant(client, client.tenant_b_id, permanent=True)
    body = _login(client, "admin@alpha-login.example.com", "AlphaPass1")
    assert body["subscription_status"] != "complimentary"

    st = client.get("/api/subscriptions/status", headers=_headers(body["access_token"]))
    assert st.json()["effective_status"] != "complimentary"
    assert (st.json().get("complimentary_grant") or None) is None


def test_active_paid_subscription_unchanged(client: TestClient):
    body = _login(client, "admin@paid-login.example.com", "PaidPass1")
    assert body["subscription_status"] == "active"

    st = client.get("/api/subscriptions/status", headers=_headers(body["access_token"]))
    assert st.status_code == 200
    assert st.json()["effective_status"] == "active"
    assert st.json()["access_allowed"] is True
    assert body["subscription_status"] == st.json()["effective_status"]


def test_no_grant_preserves_default_trial_behaviour(client: TestClient):
    body = _login(client, "admin@plain-login.example.com", "PlainPass1")
    assert body["subscription_status"] == "trial"

    st = client.get("/api/subscriptions/status", headers=_headers(body["access_token"]))
    assert st.json()["effective_status"] == "trial"
    assert body["subscription_status"] == st.json()["effective_status"]


def test_login_response_status_matches_subscription_endpoint(client: TestClient):
    _grant(client, client.tenant_a_id, permanent=True)
    body = _login(client, "admin@alpha-login.example.com", "AlphaPass1")
    st = client.get("/api/subscriptions/status", headers=_headers(body["access_token"]))
    assert body["subscription_status"] == st.json()["effective_status"]

    # Access JWT claims do not embed subscription_status; clients use the
    # auth response field (and /api/subscriptions/status / /auth/verify).
    claims = jwt.get_unverified_claims(body["access_token"])
    assert "subscription_status" not in claims


def test_refresh_reevaluates_complimentary_status(client: TestClient):
    """Refresh issues a new auth payload; it does not keep a stale expired status."""
    body = _login(client, "admin@alpha-login.example.com", "AlphaPass1")
    assert body["subscription_status"] != "complimentary"
    refresh = body["refresh_token"]

    _grant(client, client.tenant_a_id, permanent=True)

    r = client.post("/auth/refresh", json={"refresh_token": refresh})
    assert r.status_code == 200, r.text
    refreshed = r.json()
    assert refreshed["subscription_status"] == "complimentary"

    st = client.get(
        "/api/subscriptions/status",
        headers=_headers(refreshed["access_token"]),
    )
    assert st.json()["effective_status"] == "complimentary"


def test_verify_reevaluates_after_revoke(client: TestClient):
    grant = _grant(client, client.tenant_a_id, permanent=True)
    body = _login(client, "admin@alpha-login.example.com", "AlphaPass1")
    assert body["subscription_status"] == "complimentary"

    db = _db(client)
    try:
        g = db.query(ComplimentaryAccessGrant).filter_by(id=grant.id).one()
        billing_service.revoke_complimentary_grant(
            db, g, reason="post-login revoke", operator_username="test"
        )
    finally:
        db.close()

    # Existing access token is unchanged; verify recomputes live status.
    v = client.get("/auth/verify", headers=_headers(body["access_token"]))
    assert v.status_code == 200, v.text
    assert v.json()["valid"] is True
    assert v.json()["subscription_status"] != "complimentary"
