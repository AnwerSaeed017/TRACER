"""Case analyses: a brief copy for lists

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-31 00:39:38.934478
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0014"
down_revision: str | Sequence[str] | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "case_analyses",
        sa.Column(
            "brief",
            postgresql.JSONB(astext_type=sa.Text()),
            sa.Computed(
                "sections - '{options,situation,evidence,explanation,diagnosis,similar}'::text[] "
                "#- '{impact,orders}' #- '{proposal,flows}' #- '{proposal,actions}' "
                "#- '{proposal,likely,orders}'",
                persisted=True,
            ),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("case_analyses", "brief")
