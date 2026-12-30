"""data imports, and analyses found by age

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-30 22:21:47.551524
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | Sequence[str] | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "data_imports",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("source_system", sa.String(length=60), nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("tenant_id", "source_system", name=op.f("pk_data_imports")),
    )
    op.drop_index("ix_case_analyses_tenant", table_name="case_analyses")
    op.create_index("ix_case_analyses_tenant", "case_analyses", ["tenant_id", "updated_at"])


def downgrade() -> None:
    op.drop_index("ix_case_analyses_tenant", table_name="case_analyses")
    op.create_index("ix_case_analyses_tenant", "case_analyses", ["tenant_id"])
    op.drop_table("data_imports")
