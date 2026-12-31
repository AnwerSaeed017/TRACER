"""the backlog index is for the operations page only

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-31 10:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0018"
down_revision: str | Sequence[str] | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_index("ix_outbox_events_undelivered", table_name="outbox_events")
    op.create_index(
        "ix_outbox_events_backlog",
        "outbox_events",
        ["tenant_id"],
        unique=False,
        postgresql_where=sa.text("status IN ('pending', 'processing', 'dead')"),
    )


def downgrade() -> None:
    op.drop_index("ix_outbox_events_backlog", table_name="outbox_events")
    op.create_index(
        "ix_outbox_events_undelivered",
        "outbox_events",
        ["tenant_id"],
        unique=False,
        postgresql_where=sa.text("status <> 'published'"),
    )
