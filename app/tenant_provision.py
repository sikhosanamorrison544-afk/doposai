"""Shared SaaS tenant + first-admin provisioning (public register & platform owner)."""
from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, Literal, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from . import auth
from .billing import service as billing_service
from .billing.plans import VALID_PLANS
from .billing.service import VALID_COMPLIMENTARY_REASONS
from .config import TRIAL_DAYS_DEFAULT
from .models import StoreSettings, User
from .quotation_models import Tenant

logger = logging.getLogger(__name__)

ProvisionSource = Literal["public_register", "platform_owner"]
EntitlementMode = Literal["trial", "complimentary"]


class ProvisionError(ValueError):
    """Validation / uniqueness failure during tenant provisioning."""


def _slug(s: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")
    return s[:40] or "business"


def validate_admin_password(password: str) -> str:
    password = (password or "").strip()
    if len(password) < 8 or len(password) > 128:
        raise ProvisionError("Password must be 8–128 characters")
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        raise ProvisionError("Password must contain letters and numbers")
    return password


def _unique_username(db: Session, *, email_norm: str, business_name: str) -> str:
    base_username = email_norm.split("@")[0] + "-" + _slug(business_name)[:20]
    username = base_username
    n = 0
    while db.query(User).filter(User.username == username).first():
        n += 1
        username = f"{base_username}-{n}"
    return username


@dataclass(frozen=True)
class EntitlementSpec:
    """Initial access for a newly provisioned tenant."""

    mode: EntitlementMode
    trial_days: Optional[int] = None
    # complimentary — uses grant_complimentary_access (not platform_grant_subscription)
    plan: str = "pro"
    complimentary_reason: str = "support"
    complimentary_note: Optional[str] = None
    complimentary_permanent: bool = False
    complimentary_duration_days: Optional[int] = None


@dataclass
class ProvisionOutcome:
    tenant: Tenant
    admin_user: User
    tenant_uid: str
    entitlement_mode: EntitlementMode
    complimentary_grant_id: Optional[int] = None
    firestore_security_payload: Optional[Dict[str, Any]] = None

    def subscription_payload(self, db: Session) -> Dict[str, Any]:
        return billing_service.subscription_status_payload(db, self.tenant)


def _assert_email_available(
    db: Session, *, admin_email_norm: str, business_email_norm: str
) -> None:
    existing_user = (
        db.query(User)
        .filter(User.email.isnot(None), func.lower(User.email) == admin_email_norm)
        .first()
    )
    if existing_user:
        raise ProvisionError("Email already registered")
    existing_tenant = (
        db.query(Tenant)
        .filter(Tenant.email.isnot(None), func.lower(Tenant.email) == business_email_norm)
        .first()
    )
    if existing_tenant:
        raise ProvisionError("A business with this contact email already exists")


def provision_new_business(
    db: Session,
    *,
    business_name: str,
    owner_name: str,
    business_phone: str,
    admin_email: str,
    admin_password: str,
    entitlement: EntitlementSpec,
    provision_source: ProvisionSource,
    business_email: Optional[str] = None,
    actor_user_id: Optional[int] = None,
    actor_username: Optional[str] = None,
) -> ProvisionOutcome:
    """Create tenant, first admin, store settings, and initial entitlement (single transaction).

    Does not commit. Caller must commit or rollback the session.
    """
    business_name = (business_name or "").strip()
    owner_name = (owner_name or "").strip()
    if len(business_name) < 2:
        raise ProvisionError("Business name is too short")
    if len(owner_name) < 2:
        raise ProvisionError("Owner name is too short")

    phone = (business_phone or "").strip()
    if len(phone) < 6:
        raise ProvisionError("Business phone must be at least 6 characters")

    admin_email_norm = (admin_email or "").strip().lower()
    if not admin_email_norm or "@" not in admin_email_norm:
        raise ProvisionError("A valid administrator email is required")

    business_email_norm = (business_email or admin_email_norm).strip().lower()
    validate_admin_password(admin_password)
    _assert_email_available(
        db, admin_email_norm=admin_email_norm, business_email_norm=business_email_norm
    )

    if entitlement.mode == "complimentary":
        plan = (entitlement.plan or "pro").lower()
        if plan not in VALID_PLANS:
            raise ProvisionError(f"plan must be one of: {', '.join(VALID_PLANS)}")
        reason = (entitlement.complimentary_reason or "").strip().lower()
        if reason not in VALID_COMPLIMENTARY_REASONS:
            raise ProvisionError(
                "complimentary_reason must be one of: "
                + ", ".join(sorted(VALID_COMPLIMENTARY_REASONS))
            )
        if not entitlement.complimentary_permanent and not entitlement.complimentary_duration_days:
            raise ProvisionError(
                "Set complimentary_duration_days or complimentary_permanent for complimentary access"
            )

    tenant_uid = str(uuid.uuid4())
    trial_end: Optional[datetime] = None
    initial_sub_status = "trial"

    if entitlement.mode == "trial":
        days = entitlement.trial_days if entitlement.trial_days is not None else TRIAL_DAYS_DEFAULT
        days = max(1, min(int(days), 365))
        trial_end = datetime.utcnow() + timedelta(days=days)
        initial_sub_status = "trial"
    else:
        initial_sub_status = "active"

    try:
        tenant = Tenant(
            tenant_uid=tenant_uid,
            name=business_name,
            owner_name=owner_name,
            phone=phone,
            email=business_email_norm,
            is_active=True,
            subscription_status=initial_sub_status,
            trial_ends_at=trial_end,
            firestore_doc_id=None,
        )
        db.add(tenant)
        db.flush()

        username = _unique_username(
            db, email_norm=admin_email_norm, business_name=business_name
        )
        user = User(
            username=username,
            full_name=owner_name,
            email=admin_email_norm,
            password_hash=auth.get_password_hash(admin_password),
            role="admin",
            tenant_id=tenant.id,
            is_active=True,
        )
        db.add(user)
        db.flush()

        db.add(
            StoreSettings(
                tenant_id=tenant.id,
                store_name=business_name,
                store_phone=phone or None,
                store_location=None,
            )
        )

        grant_id: Optional[int] = None
        if entitlement.mode == "trial":
            billing_service.create_trial_subscription(db, tenant, sync_firestore=False)
        else:
            ends_at = None
            if not entitlement.complimentary_permanent and entitlement.complimentary_duration_days:
                ends_at = datetime.utcnow() + timedelta(
                    days=int(entitlement.complimentary_duration_days)
                )
            grant = billing_service.grant_complimentary_access(
                db,
                tenant,
                plan=entitlement.plan,
                reason=entitlement.complimentary_reason,
                note=entitlement.complimentary_note,
                ends_at=ends_at,
                permanent=entitlement.complimentary_permanent,
                operator_user_id=actor_user_id,
                operator_username=actor_username or provision_source,
                commit=False,
                sync_firestore=False,
            )
            grant_id = grant.id

        db.flush()
    except Exception:
        db.rollback()
        raise

    security_payload: Dict[str, Any] = {
        "tenant_uid": tenant_uid,
        "business_name": tenant.name,
        "owner_email": admin_email_norm,
        "subscription_status": tenant.subscription_status,
        "trial_ends_at": trial_end.isoformat() + "Z" if trial_end else None,
        "created_at": datetime.utcnow().isoformat() + "Z",
        "provision_source": provision_source,
    }

    logger.info(
        "Provisioned tenant uid=%s id=%s admin_user=%s source=%s mode=%s",
        tenant_uid,
        tenant.id,
        user.username,
        provision_source,
        entitlement.mode,
    )

    return ProvisionOutcome(
        tenant=tenant,
        admin_user=user,
        tenant_uid=tenant_uid,
        entitlement_mode=entitlement.mode,
        complimentary_grant_id=grant_id,
        firestore_security_payload=security_payload,
    )