"""plans, holds, execution, governance, memory, passages

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-30 21:10:18.933080
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009"
down_revision: str | Sequence[str] | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "episodes",
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("cause", sa.String(length=60), nullable=False),
        sa.Column("entity_ids", postgresql.ARRAY(sa.String(length=64)), nullable=False),
        sa.Column("actions", postgresql.ARRAY(sa.String(length=60)), nullable=False),
        sa.Column("strategy", sa.String(length=30), nullable=False),
        sa.Column("succeeded", sa.Boolean(), nullable=False),
        sa.Column("predicted_cost", sa.Numeric(), nullable=False),
        sa.Column("predicted_late_orders", sa.Integer(), nullable=False),
        sa.Column("late_orders_if_nothing", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("happened_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("case_id", name=op.f("pk_episodes")),
    )
    op.create_index(
        "ix_episodes_tenant_happened", "episodes", ["tenant_id", "happened_at"], unique=False
    )
    op.create_table(
        "execution_attempts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("plan_id", sa.Uuid(), nullable=False),
        sa.Column("plan_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("action_index", sa.Integer(), nullable=False),
        sa.Column("target", sa.String(length=10), nullable=False),
        sa.Column("operation", sa.String(length=100), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("reversible", sa.Boolean(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("tries", sa.Integer(), nullable=False),
        sa.Column("max_tries", sa.Integer(), nullable=False),
        sa.Column("external_reference", sa.String(length=200), nullable=True),
        sa.Column(
            "last_failure",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "(status IN ('committed', 'compensated')) = (external_reference IS NOT NULL)",
            name=op.f("ck_execution_attempts_applied_has_reference"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'executing', 'committed', 'failed', 'compensated', 'outcome_unknown')",
            name=op.f("ck_execution_attempts_status_valid"),
        ),
        sa.CheckConstraint(
            "target IN ('erp', 'wms')", name=op.f("ck_execution_attempts_target_valid")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_execution_attempts")),
        sa.UniqueConstraint("idempotency_key", name=op.f("uq_execution_attempts_idempotency_key")),
        sa.UniqueConstraint(
            "tenant_id",
            "plan_id",
            "plan_fingerprint",
            "action_index",
            name="uq_execution_attempts_action",
        ),
    )
    op.create_table(
        "passages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("source_name", sa.String(length=100), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "search",
            postgresql.TSVECTOR(),
            sa.Computed(
                "to_tsvector('english', text) || to_tsvector('simple', text)", persisted=True
            ),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_passages")),
        sa.UniqueConstraint(
            "tenant_id",
            "document_id",
            "ordinal",
            name=op.f("uq_passages_tenant_id_document_id_ordinal"),
        ),
    )
    op.create_index(
        "ix_passages_search", "passages", ["search"], unique=False, postgresql_using="gin"
    )
    op.create_index(
        "ix_passages_text_trgm",
        "passages",
        ["text"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"text": "gin_trgm_ops"},
    )
    op.create_table(
        "recovery_plans",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("content", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("proposed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "approval", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True
        ),
        sa.Column("endorsements", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("violations", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status_reason", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "(status = 'approved') = (approval IS NOT NULL)",
            name=op.f("ck_recovery_plans_approval_present"),
        ),
        sa.CheckConstraint(
            "approval IS NULL OR approval->>'fingerprint' = fingerprint",
            name=op.f("ck_recovery_plans_approval_matches_content"),
        ),
        sa.CheckConstraint(
            "status IN ('proposed', 'validated', 'approved', 'rejected', 'withdrawn')",
            name=op.f("ck_recovery_plans_status_valid"),
        ),
        sa.CheckConstraint(
            "revision >= 1 AND version >= 0", name=op.f("ck_recovery_plans_counters_valid")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recovery_plans")),
        sa.UniqueConstraint(
            "tenant_id", "case_id", name=op.f("uq_recovery_plans_tenant_id_case_id")
        ),
    )
    op.create_table(
        "supply_holds",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("source_id", sa.String(length=64), nullable=False),
        sa.Column("product_id", sa.String(length=64), nullable=False),
        sa.Column("order_id", sa.String(length=64), nullable=False),
        sa.Column("quantity", sa.Numeric(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_supply_holds_quantity_positive")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_supply_holds")),
    )
    op.create_index(
        "ix_supply_holds_active",
        "supply_holds",
        ["tenant_id", "expires_at"],
        unique=False,
        postgresql_where="released_at IS NULL",
    )
    op.create_index("ix_supply_holds_case", "supply_holds", ["tenant_id", "case_id"], unique=False)
    op.create_table(
        "tenants",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tenants")),
    )
    op.create_table(
        "api_tokens",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("token_sha256", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "role IN ('viewer', 'planner', 'approver', 'admin')",
            name=op.f("ck_api_tokens_role_valid"),
        ),
        sa.CheckConstraint(
            "token_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_api_tokens_sha256_format")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_api_tokens_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_api_tokens")),
        sa.UniqueConstraint("token_sha256", name=op.f("uq_api_tokens_token_sha256")),
    )
    op.create_index("ix_api_tokens_tenant", "api_tokens", ["tenant_id"], unique=False)
    op.create_table(
        "tenant_policies",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("content", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=100), nullable=False),
        sa.CheckConstraint("version >= 1", name=op.f("ck_tenant_policies_version_positive")),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_tenant_policies_tenant_id_tenants")
        ),
        sa.PrimaryKeyConstraint("tenant_id", "version", name=op.f("pk_tenant_policies")),
    )
    op.add_column(
        "disruption_cases",
        sa.Column(
            "mentions", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
    )


def downgrade() -> None:
    op.drop_column("disruption_cases", "mentions")
    op.drop_table("tenant_policies")
    op.drop_index("ix_api_tokens_tenant", table_name="api_tokens")
    op.drop_table("api_tokens")
    op.drop_table("tenants")
    op.drop_index("ix_supply_holds_case", table_name="supply_holds")
    op.drop_index(
        "ix_supply_holds_active", table_name="supply_holds", postgresql_where="released_at IS NULL"
    )
    op.drop_table("supply_holds")
    op.drop_table("recovery_plans")
    op.drop_index(
        "ix_passages_text_trgm",
        table_name="passages",
        postgresql_using="gin",
        postgresql_ops={"text": "gin_trgm_ops"},
    )
    op.drop_index("ix_passages_search", table_name="passages", postgresql_using="gin")
    op.drop_table("passages")
    op.drop_table("execution_attempts")
    op.drop_index("ix_episodes_tenant_happened", table_name="episodes")
    op.drop_table("episodes")
