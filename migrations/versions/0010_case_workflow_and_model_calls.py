"""case workflow and model calls

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-30 21:22:40.502720
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010"
down_revision: str | Sequence[str] | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _channels(*names: str) -> None:
    constraint = op.f("ck_source_documents_channel_valid")
    listed = ", ".join(repr(n) for n in names)
    op.drop_constraint(constraint, "source_documents", type_="check")
    op.create_check_constraint(constraint, "source_documents", f"channel IN ({listed})")


def upgrade() -> None:
    _channels("webhook", "email", "import")
    # LangGraph creates and upgrades its own checkpoint tables. They hold only "which step is
    # next" and can be dropped at any time, so they stay out of the application's schema.
    op.execute("CREATE SCHEMA IF NOT EXISTS langgraph")
    op.create_table(
        "case_analyses",
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("sections", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("case_id", name=op.f("pk_case_analyses")),
    )
    op.create_index("ix_case_analyses_tenant", "case_analyses", ["tenant_id"], unique=False)
    op.create_table(
        "model_calls",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("case_id", sa.Uuid(), nullable=True),
        sa.Column("task", sa.String(length=40), nullable=False),
        sa.Column("prompt_version", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("model", sa.String(length=100), nullable=False),
        sa.Column("tokens_in", sa.Integer(), nullable=False),
        sa.Column("tokens_out", sa.Integer(), nullable=False),
        sa.Column("milliseconds", sa.Integer(), nullable=False),
        sa.Column("outcome", sa.String(length=40), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_calls")),
    )
    op.create_index("ix_model_calls_at", "model_calls", ["at"], unique=False)
    op.create_index("ix_model_calls_tenant_at", "model_calls", ["tenant_id", "at"], unique=False)
    op.create_table(
        "workflow_runs",
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("wakes", sa.Integer(), nullable=False),
        sa.Column("handled", sa.Integer(), server_default="0", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("claim_token", sa.Uuid(), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'waiting', 'done', 'failed')",
            name=op.f("ck_workflow_runs_status_valid"),
        ),
        sa.CheckConstraint(
            "(claim_token IS NULL) = (lease_expires_at IS NULL)",
            name=op.f("ck_workflow_runs_claim_has_lease"),
        ),
        sa.CheckConstraint(
            "handled <= wakes AND attempts >= 0", name=op.f("ck_workflow_runs_counters_valid")
        ),
        sa.PrimaryKeyConstraint("case_id", name=op.f("pk_workflow_runs")),
    )
    op.create_index(
        "ix_workflow_runs_due",
        "workflow_runs",
        ["due_at"],
        unique=False,
        postgresql_where=sa.text("handled < wakes"),
    )
    op.create_index(
        "ix_workflow_runs_tenant_status", "workflow_runs", ["tenant_id", "status"], unique=False
    )
    op.create_table(
        "workflow_steps",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("step", sa.String(length=20), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("result", sa.Text(), nullable=False),
        sa.Column("failed", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_steps")),
    )
    op.create_index(
        "ix_workflow_steps_case", "workflow_steps", ["tenant_id", "case_id", "id"], unique=False
    )


def downgrade() -> None:
    op.execute("DROP SCHEMA IF EXISTS langgraph CASCADE")
    op.execute("DELETE FROM source_documents WHERE channel = 'import'")
    _channels("webhook", "email")
    op.drop_index("ix_workflow_steps_case", table_name="workflow_steps")
    op.drop_table("workflow_steps")
    op.drop_index("ix_workflow_runs_tenant_status", table_name="workflow_runs")
    op.drop_index(
        "ix_workflow_runs_due",
        table_name="workflow_runs",
        postgresql_where=sa.text("handled < wakes"),
    )
    op.drop_table("workflow_runs")
    op.drop_index("ix_model_calls_tenant_at", table_name="model_calls")
    op.drop_index("ix_model_calls_at", table_name="model_calls")
    op.drop_table("model_calls")
    op.drop_index("ix_case_analyses_tenant", table_name="case_analyses")
    op.drop_table("case_analyses")
