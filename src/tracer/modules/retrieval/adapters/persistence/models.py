"""Searchable passages of source documents. Derived data: it can always be rebuilt."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import Computed, DateTime, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from tracer.platform.database.base import Base

# English stemming for natural language plus unstemmed tokens, so codes and other languages
# still match exactly.
SEARCH_VECTOR = "to_tsvector('english', text) || to_tsvector('simple', text)"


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
