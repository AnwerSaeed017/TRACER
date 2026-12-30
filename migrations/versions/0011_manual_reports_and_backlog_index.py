"""manual reports and backlog index

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-30 23:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | Sequence[str] | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _channels(*names: str) -> None:
    constraint = op.f("ck_source_documents_channel_valid")
    listed = ", ".join(repr(n) for n in names)
    op.drop_constraint(constraint, "source_documents", type_="check")
    op.create_check_constraint(constraint, "source_documents", f"channel IN ({listed})")


def upgrade() -> None:
    _channels("webhook", "email", "manual", "import")
    op.create_index(
        "ix_outbox_events_undelivered",
        "outbox_events",
        ["tenant_id"],
        unique=False,
        postgresql_where=sa.text("status <> 'published'"),
    )


def downgrade() -> None:
    # Fails, on purpose, if there are manual reports: evidence is never deleted to go back.
    op.drop_index("ix_outbox_events_undelivered", table_name="outbox_events")
    _channels("webhook", "email", "import")
