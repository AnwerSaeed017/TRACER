from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Boolean, DateTime, Index, Integer, Numeric, String, Text, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from tracer.platform.database.base import Base


class EpisodeRecord(Base):
    __tablename__ = "episodes"

    case_id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID]
    kind: Mapped[str] = mapped_column(String(40))
    cause: Mapped[str] = mapped_column(String(60))
    entity_ids: Mapped[list[str]] = mapped_column(ARRAY(String(64)))
    actions: Mapped[list[str]] = mapped_column(ARRAY(String(60)))
    strategy: Mapped[str] = mapped_column(String(30))
    succeeded: Mapped[bool] = mapped_column(Boolean)
    predicted_cost: Mapped[Decimal] = mapped_column(Numeric)
    predicted_late_orders: Mapped[int] = mapped_column(Integer)
    late_orders_if_nothing: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3))
    summary: Mapped[str] = mapped_column(Text)
    promises: Mapped[list[list[str]]] = mapped_column(JSONB, server_default=text("'[]'"))
    happened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_episodes_tenant_happened", "tenant_id", "happened_at"),)
