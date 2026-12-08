"""Billing tables: subscriptions, subscription_payments, billing_logs.

Idempotent: safe when ``Base.metadata.create_all`` already created these tables
(Render / empty-DB init runs create_all before ``alembic upgrade head``).
Requires ``tenants`` to exist before creating any missing billing table.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0002_billing_subscriptions"
down_revision = "0001_placeholder"
branch_labels = None
depends_on = None


def _insp():
    return inspect(op.get_bind())


def _has_table(name: str) -> bool:
    return _insp().has_table(name)


def _ensure_index(name: str, table: str, columns: list) -> None:
    if not _has_table(table):
        return
    existing = {idx["name"] for idx in _insp().get_indexes(table)}
    if name in existing:
        return
    op.create_index(name, table, columns)


def upgrade() -> None:
    if not _has_table("tenants"):
        raise RuntimeError(
            "Alembic 0002 requires tenants table; run create_all / core schema first"
        )

    if not _has_table("subscriptions"):
        op.create_table(
            "subscriptions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "tenant_id",
                sa.Integer(),
                sa.ForeignKey("tenants.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("plan", sa.String(32), server_default="starter"),
            sa.Column("billing_cycle", sa.String(16), nullable=True),
            sa.Column("status", sa.String(32), server_default="trial"),
            sa.Column("trial_start", sa.DateTime(), nullable=True),
            sa.Column("trial_end", sa.DateTime(), nullable=True),
            sa.Column("subscription_start", sa.DateTime(), nullable=True),
            sa.Column("subscription_end", sa.DateTime(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
            sa.UniqueConstraint("tenant_id", name="uq_subscriptions_tenant_id"),
        )
    _ensure_index("ix_subscriptions_tenant_id", "subscriptions", ["tenant_id"])
    _ensure_index("ix_subscriptions_status", "subscriptions", ["status"])

    if not _has_table("subscription_payments"):
        op.create_table(
            "subscription_payments",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "tenant_id",
                sa.Integer(),
                sa.ForeignKey("tenants.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("payment_reference", sa.String(64), nullable=False),
            sa.Column("paynow_reference", sa.String(64), nullable=True),
            sa.Column("poll_url", sa.Text(), nullable=True),
            sa.Column("amount", sa.Numeric(12, 2), nullable=False),
            sa.Column("currency", sa.String(8), server_default="USD"),
            sa.Column("status", sa.String(32), server_default="pending"),
            sa.Column("payment_method", sa.String(32), server_default="ecocash"),
            sa.Column("plan", sa.String(32), nullable=True),
            sa.Column("billing_cycle", sa.String(16), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("paid_at", sa.DateTime(), nullable=True),
            sa.UniqueConstraint(
                "payment_reference", name="uq_subscription_payments_reference"
            ),
        )
    _ensure_index(
        "ix_subscription_payments_tenant_id", "subscription_payments", ["tenant_id"]
    )

    if not _has_table("billing_logs"):
        op.create_table(
            "billing_logs",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "tenant_id",
                sa.Integer(),
                sa.ForeignKey("tenants.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("event_type", sa.String(64), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
        )
    _ensure_index("ix_billing_logs_tenant_id", "billing_logs", ["tenant_id"])


def downgrade() -> None:
    if _has_table("billing_logs"):
        op.drop_table("billing_logs")
    if _has_table("subscription_payments"):
        op.drop_table("subscription_payments")
    if _has_table("subscriptions"):
        op.drop_table("subscriptions")
