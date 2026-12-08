"""One-click Grant Free Access: UI contract + complimentary API behaviour."""
from __future__ import annotations

import os
from datetime import datetime, timedelta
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
from app.billing.models import ComplimentaryAccessGrant, Subscription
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
                tenant_uid="ten-owner-fa",
                name="Owner Co",
                owner_name="Owner",
                email="email-owner@example.com",
                is_active=True,
                subscription_status="active",
            )
            t_a = Tenant(
                tenant_uid="ten-a-fa",
                name="Alpha Shop",
                owner_name="Alice",
                email="alice@alpha.example.com",
                is_active=True,
                subscription_status="trial",
                trial_ends_at=datetime.utcnow() + timedelta(days=7),
            )
            t_b = Tenant(
                tenant_uid="ten-b-fa",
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
            admin_b = User(
                username="beta_admin",
                email="admin@beta.example.com",
                full_name="Beta Admin",
                password_hash=auth_mod.get_password_hash("BetaPass1"),
                role="admin",
                is_active=True,
                tenant_id=t_b.id,
            )
            db.add_all([owner, admin_a, admin_b])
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
                    Subscription(
                        tenant_id=t_a.id,
                        plan="starter",
                        status="trial",
                        trial_start=datetime.utcnow(),
                        trial_end=datetime.utcnow() + timedelta(days=7),
                    ),
                    Subscription(
                        tenant_id=t_b.id,
                        plan="business",
                        status="expired",
                        subscription_end=datetime.utcnow() - timedelta(days=3),
                    ),
                ]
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


# ── UI contract (no Business ID entry) ───────────────────────────────────────


def test_free_access_ui_has_no_business_id_input():
    html = Path("templates/platform-tenants.html").read_text(encoding="utf-8")
    assert 'id="free-access-modal-backdrop"' in html
    assert "Grant Free Access" in html
    assert "Permanent Free Access" in html
    assert "Time-Limited Free Access" in html
    assert 'id="free-access-business-name"' in html
    assert 'id="free-access-kind-permanent"' in html
    assert 'id="free-access-kind-timed"' in html
    assert 'id="free-access-days"' in html
    assert 'id="free-access-review-btn"' in html
    assert 'id="free-access-confirm-btn"' in html
    assert 'id="free-access-revoke-btn"' in html
    # Removed editable Business ID field from complimentary grant UX
    assert 'id="comp-grant-tenant"' not in html
    assert 'id="comp-grant-modal-backdrop"' not in html
    free_modal = html.split('id="free-access-modal-backdrop"', 1)[1]
    assert 'type="number" id="free-access-tenant"' not in free_modal
    assert "No Business ID entry required" in free_modal


def test_platform_tenants_js_cache_bust_version_is_current():
    """Force Cloudflare/browser to fetch the tenant-loading fix after deploy.

    Production HTML previously kept ?v=12 across the dropdown fix, so doposai.com
    could keep serving a stale platform-tenants.js (CF max-age=14400).
    """
    html = Path("templates/platform-tenants.html").read_text(encoding="utf-8")
    assert 'src="/static/js/platform-tenants.js?v=13"' in html
    assert "platform-tenants.js?v=12" not in html
    js = Path("static/js/platform-tenants.js").read_text(encoding="utf-8")
    # Asset referenced by v=13 must still include the empty-cache tenant load.
    assert "_tenantsById.size === 0" in js
    assert "await loadTenants()" in js
    assert "populateFreeAccessBusinessPicker()" in js


def test_free_access_js_uses_selected_tenant_id_and_refreshes():
    js = Path("static/js/platform-tenants.js").read_text(encoding="utf-8")
    assert "function openFreeAccessModal" in js
    assert "function submitFreeAccessGrant" in js
    assert "function wireFreeAccessModal" in js
    assert "js-grant-free" in js
    assert "tenant_id: parseInt(tenantId, 10)" in js
    assert "'/api/platform/complimentary-grants'" in js or '"/api/platform/complimentary-grants"' in js
    # One-click from row uses dataset tenant id — never prompts for Business ID
    assert "Enter a business ID" not in js
    assert "comp-grant-tenant" not in js
    # Refresh after grant
    assert "await loadTenants()" in js
    chunk_start = js.find("async function submitFreeAccessGrant")
    assert chunk_start >= 0
    chunk = js[chunk_start : chunk_start + 2200]
    assert "loadTenants()" in chunk
    assert "loadGrants" in chunk
    assert "refreshTenantDetailIfOpen" in chunk
    assert "refreshFreeAccessStatus" in chunk
    assert "permanent" in chunk
    assert "duration_days" in chunk


def test_actions_cell_exposes_grant_free_access():
    js = Path("static/js/platform-tenants.js").read_text(encoding="utf-8")
    start = js.find("function renderActionsCell")
    chunk = js[start : start + 1800]
    assert "js-grant-free" in chunk
    assert "Grant Free Access" in chunk
    sub_start = js.find("function renderSubscriptionActionsCell")
    sub_chunk = js[sub_start : sub_start + 1200]
    assert "js-grant-free" in sub_chunk
    assert "Grant Free Access" in sub_chunk


def _open_free_access_modal_source() -> str:
    js = Path("static/js/platform-tenants.js").read_text(encoding="utf-8")
    start = js.find("async function openFreeAccessModal")
    assert start >= 0
    end = js.find("\n    function buildFreeAccessReviewHtml", start)
    assert end > start
    return js[start:end]


def test_grants_section_does_not_preload_tenants_but_modal_loads_when_cache_empty():
    """Opening Grants first must still be able to fill the business picker."""
    js = Path("static/js/platform-tenants.js").read_text(encoding="utf-8")
    # Grants section historically only loads grant rows — not the tenant cache.
    assert "else if (name === 'grants') await loadGrants();" in js
    assert "await loadSection('overview')" in js

    modal = _open_free_access_modal_source()
    # Empty-cache path (Grants → Grant free access without visiting Businesses)
    assert "_tenantsById.size === 0" in modal
    assert "await loadTenants()" in modal
    assert "populateFreeAccessBusinessPicker()" in modal
    # Populate only after a successful load attempt for the empty-cache path
    empty_branch = modal[modal.find("_tenantsById.size === 0") :]
    assert empty_branch.find("await loadTenants()") < empty_branch.find(
        "populateFreeAccessBusinessPicker()"
    )


def test_free_access_modal_shows_error_when_tenant_load_fails():
    modal = _open_free_access_modal_source()
    assert "Could not load businesses" in modal
    assert "error" in modal
    # Failed load must not leave a silent empty "choose a business" list
    assert "Could not load businesses</option>" in modal or (
        "Could not load businesses" in modal and "return;" in modal
    )
    fail_branch = modal[modal.find("if (!loaded)") :]
    assert "return;" in fail_branch
    assert fail_branch.find("return;") < fail_branch.find(
        "populateFreeAccessBusinessPicker()"
    ) or "populateFreeAccessBusinessPicker()" not in fail_branch


def test_free_access_modal_row_path_skips_business_picker_load():
    """Per-row Grant Free Access keeps the preselected tenant and hides picker."""
    modal = _open_free_access_modal_source()
    row_branch = modal[
        modal.find("if (row && row.id != null)") : modal.find("} else {")
    ]
    assert "m.backdrop.dataset.tenantId = String(row.id)" in row_branch
    assert "pickerWrap" in row_branch and "display = 'none'" in row_branch
    assert "await loadTenants()" not in row_branch
    assert "populateFreeAccessBusinessPicker()" not in row_branch
    assert "await refreshFreeAccessStatus(row.id)" in row_branch


def test_load_tenants_coalesces_in_flight_requests_and_reports_success():
    js = Path("static/js/platform-tenants.js").read_text(encoding="utf-8")
    assert "let _tenantsLoadPromise = null;" in js
    start = js.find("function loadTenants()")
    assert start >= 0
    end = js.find("\n    function renderTenantRows", start)
    assert end > start
    chunk = js[start:end]
    assert "if (_tenantsLoadPromise) return _tenantsLoadPromise;" in chunk
    assert "return true;" in chunk
    assert "return false;" in chunk
    assert "_tenantsLoadPromise = null;" in chunk


# ── Backend: permanent / timed / auth / isolation / audit / revoke ────────────


def test_grant_permanent_free_access_uses_tenant_id(client: TestClient):
    h = _owner_headers(client)
    tid = client.tenant_b_id
    r = client.post(
        "/api/platform/complimentary-grants",
        headers=h,
        json={
            "tenant_id": tid,
            "plan": "pro",
            "reason": "support",
            "permanent": True,
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["grant"]["tenant_id"] == tid
    assert body["grant"]["permanent"] is True
    assert body["grant"]["ends_at"] is None
    assert body["grant"]["active"] is True
    assert body["subscription"]["effective_status"] == "complimentary"
    assert body["subscription"]["access_allowed"] is True
    assert body["payment_created"] is False


def test_grant_time_limited_free_access(client: TestClient):
    h = _owner_headers(client)
    tid = client.tenant_a_id
    before = datetime.utcnow()
    r = client.post(
        "/api/platform/complimentary-grants",
        headers=h,
        json={
            "tenant_id": tid,
            "plan": "business",
            "reason": "demo",
            "permanent": False,
            "duration_days": 14,
        },
    )
    assert r.status_code == 200, r.text
    g = r.json()["grant"]
    assert g["tenant_id"] == tid
    assert g["permanent"] is False
    assert g["ends_at"] is not None
    ends = datetime.fromisoformat(g["ends_at"].replace("Z", ""))
    assert ends > before + timedelta(days=13)
    assert ends < before + timedelta(days=15)
    assert r.json()["subscription"]["access_allowed"] is True


def test_reject_unauthorised_administrators(client: TestClient):
    h = _admin_a_headers(client)
    r = client.post(
        "/api/platform/complimentary-grants",
        headers=h,
        json={
            "tenant_id": client.tenant_b_id,
            "plan": "pro",
            "reason": "support",
            "permanent": True,
        },
    )
    assert r.status_code == 403


def test_prevent_cross_tenant_side_effects(client: TestClient):
    h = _owner_headers(client)
    tid_a = client.tenant_a_id
    tid_b = client.tenant_b_id
    r = client.post(
        "/api/platform/complimentary-grants",
        headers=h,
        json={
            "tenant_id": tid_a,
            "plan": "pro",
            "reason": "testing",
            "permanent": True,
        },
    )
    assert r.status_code == 200, r.text

    detail_b = client.get(f"/api/platform/tenants/{tid_b}", headers=h)
    assert detail_b.status_code == 200
    sub_b = detail_b.json()["subscription"]
    assert sub_b.get("entitlement_source") != "complimentary"
    assert sub_b["effective_status"] != "complimentary"

    db_gen = app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        grants_b = (
            db.query(ComplimentaryAccessGrant)
            .filter(
                ComplimentaryAccessGrant.tenant_id == tid_b,
                ComplimentaryAccessGrant.revoked_at.is_(None),
            )
            .count()
        )
        assert grants_b == 0
        grants_a = (
            db.query(ComplimentaryAccessGrant)
            .filter(
                ComplimentaryAccessGrant.tenant_id == tid_a,
                ComplimentaryAccessGrant.revoked_at.is_(None),
            )
            .count()
        )
        assert grants_a == 1
    finally:
        try:
            next(db_gen)
        except StopIteration:
            pass


def test_audit_history_records_grant_and_revoke(client: TestClient):
    h = _owner_headers(client)
    tid = client.tenant_b_id
    r = client.post(
        "/api/platform/complimentary-grants",
        headers=h,
        json={
            "tenant_id": tid,
            "plan": "pro",
            "reason": "promotional",
            "duration_days": 7,
        },
    )
    assert r.status_code == 200, r.text
    grant_id = r.json()["grant"]["id"]

    rev = client.post(
        f"/api/platform/complimentary-grants/{grant_id}/revoke",
        headers=h,
        json={"reason": "One-click revoke test"},
    )
    assert rev.status_code == 200, rev.text
    assert rev.json()["grant"]["active"] is False
    assert rev.json()["subscription"]["access_allowed"] is False

    logs = client.get("/api/platform/audit-logs", headers=h)
    assert logs.status_code == 200
    actions = {i["action"] for i in logs.json()["items"]}
    assert "platform.complimentary.grant" in actions
    assert "platform.complimentary.revoke" in actions


def test_tenant_detail_refreshes_subscription_after_grant(client: TestClient):
    """Mirrors UI refresh: after grant, tenant detail shows complimentary access."""
    h = _owner_headers(client)
    tid = client.tenant_b_id

    before = client.get(f"/api/platform/tenants/{tid}", headers=h)
    assert before.status_code == 200
    assert before.json()["subscription"]["effective_status"] != "complimentary"

    grant = client.post(
        "/api/platform/complimentary-grants",
        headers=h,
        json={
            "tenant_id": tid,
            "plan": "pro",
            "reason": "support",
            "permanent": True,
        },
    )
    assert grant.status_code == 200

    after = client.get(f"/api/platform/tenants/{tid}", headers=h)
    assert after.status_code == 200
    sub = after.json()["subscription"]
    assert sub["effective_status"] == "complimentary"
    assert sub["access_allowed"] is True
    assert sub["entitlement_source"] == "complimentary"
    cg = sub.get("complimentary_grant") or {}
    assert cg.get("permanent") is True or cg.get("ends_at") is None


def test_require_subscription_access_unused_on_core_routes():
    """Enforcement investigation: middleware exists but is not wired to core APIs."""
    middleware = Path("app/billing/middleware.py").read_text(encoding="utf-8")
    assert "def require_subscription_access" in middleware
    assert "HTTP_402_PAYMENT_REQUIRED" in middleware

    app_py_files = list(Path("app").rglob("*.py"))
    usages = []
    for path in app_py_files:
        if path.name == "middleware.py":
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "require_subscription_access" in text:
            usages.append(str(path))
    assert usages == [], f"Unexpected wiring: {usages}"
