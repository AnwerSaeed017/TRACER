"""codes are found however they are written

Revision ID: 0019
Revises: 0018
Create Date: 2027-01-01 10:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0019"
down_revision: str | Sequence[str] | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BEFORE = "to_tsvector('english', text) || to_tsvector('simple', text)"
_CLOSED_UP = (
    r"regexp_replace(regexp_replace(text, '(\w)[-_/.]+(?=[0-9])', '\1', 'g'), "
    r"'(\D) +(?=[0-9])', '\1', 'g')"
)


def _search_column(expression: str) -> None:
    # Derived data: PostgreSQL fills it again for the passages that exist (it rewrites the table).
    op.drop_column("passages", "search")
    op.add_column(
        "passages",
        sa.Column(
            "search",
            postgresql.TSVECTOR(),
            sa.Computed(expression, persisted=True),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_passages_search", "passages", ["search"], unique=False, postgresql_using="gin"
    )


def upgrade() -> None:
    _search_column(f"{_BEFORE} || to_tsvector('simple', {_CLOSED_UP})")


def downgrade() -> None:
    _search_column(_BEFORE)
