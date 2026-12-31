"""Searchable passages of source documents. Derived data: it can always be rebuilt."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import Computed, DateTime, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from tracer.platform.database.base import Base

# A code is written with a hyphen, a space or nothing between its letters and its number, and
# PostgreSQL reads the "-0012" of SHIP-0012 as a negative number. So the text is indexed a second
# time with its codes closed up (SHIP0012); ``store.closed_up`` does the same with a question.
INSIDE_A_CODE = r"(\w)[-_/.]+(?=[0-9])"
BEFORE_A_NUMBER = r"(\D) +(?=[0-9])"
CLOSED_UP = (
    f"regexp_replace(regexp_replace(text, '{INSIDE_A_CODE}', '\\1', 'g'), "
    f"'{BEFORE_A_NUMBER}', '\\1', 'g')"
)
# English stemming for natural language plus unstemmed tokens, so other languages match exactly.
SEARCH_VECTOR = (
    "to_tsvector('english', text) || to_tsvector('simple', text) "
    f"|| to_tsvector('simple', {CLOSED_UP})"
)


class PassageRecord(Base):
    __tablename__ = "passages"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID]
    document_id: Mapped[UUID]
    ordinal: Mapped[int] = mapped_column(Integer)
    source_name: Mapped[str] = mapped_column(String(100))
    title: Mapped[str] = mapped_column(String(300))
    text: Mapped[str] = mapped_column(Text)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    search: Mapped[str] = mapped_column(TSVECTOR, Computed(SEARCH_VECTOR, persisted=True))

    __table_args__ = (
        UniqueConstraint("tenant_id", "document_id", "ordinal"),
        Index("ix_passages_search", "search", postgresql_using="gin"),
        Index(
            "ix_passages_text_trgm",
            "text",
            postgresql_using="gin",
            postgresql_ops={"text": "gin_trgm_ops"},
        ),
    )
