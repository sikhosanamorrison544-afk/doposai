"""Add complimentary_access_grants (audited platform free access).

Revision ID: 0003_complimentary_access_grants
Revises: 0002_billing_subscriptions
Create Date: 2026-11-23

Safe for environments where ``Base.metadata.create_all`` already created this
table at app startup: upgrade is a no-op for the table body and only ensures
indexes that may be missing.
"""
from __future__ import annotations

from typing import Sequence, Tuple, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision: str = "0003_complimentary_access_grants"
down_revision: Union[str, None] = "0002_billing_subscriptions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "complimentary_access_grants"

# Must match app.billing.models.ComplimentaryAccessGrant / SQLAlchemy metadata
_INDEXES: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("ix_complimentary_access_grants_tenant_id", ("tenant_id",)),
    ("ix_complimentary_access_grants_reason", ("reason",)),
    ("ix_complimentary_access_grants_starts_at", ("starts_at",)),
    ("ix_complimentary_access_grants_ends_at", ("ends_at",)),
    ("ix_complimentary_access_grants_granted_by_user_id", ("granted_by_user_id",)),
    ("ix_complimentary_access_grants_revoked_at", ("revoked_at",)),
    ("ix_complimentary_access_grants_created_at", ("created_at",)),
)


def _insp():
    return inspect(op.get_bind())


def _has_table() -> bool:
    return _insp().has_table(_TABLE)


def _existing_index_names() -> set[str]:
    if not _has_table():
        return set()
    return {idx["name"] for idx in _insp().get_indexes(_TABLE)}


def _ensure_indexes() -> None:
    existing = _existing_index_names()
    for name, columns in _INDEXES:
        if name in existing:
            continue
        op.create_index(name, _TABLE, list(columns), unique=False)


def upgrade() -> None:
    if _has_table():
        _ensure_indexes()
        return

    op.create_table(
        _TABLE,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.Integer(),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("plan", sa.String(length=32), nullable=False, server_default="pro"),
        sa.Column("reason", sa.String(length=40), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("starts_at", sa.DateTime(), nullable=False),
        sa.Column("ends_at", sa.DateTime(), nullable=True),
        sa.Column("granted_by_user_id", sa.Integer(), nullable=True),
        sa.Column("granted_by_username", sa.String(length=50), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_by_user_id", sa.Integer(), nullable=True),
        sa.Column("revoked_by_username", sa.String(length=50), nullable=True),
        sa.Column("revoke_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    _ensure_indexes()


def downgrade() -> None:
    """Drop complimentary_access_grants.

    WARNING: This permanently deletes all complimentary grant rows. Intended for
    disposable / development databases only. Do not run against production unless
    you explicitly intend to retire complimentary entitlements.
    """
    if _has_table():
        op.drop_table(_TABLE)