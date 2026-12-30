from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from tracer.modules.decisioning.domain.values import PlanStatus
from tracer.platform.database.base import Base

_STATUSES = ", ".join(repr(s.value) for s in PlanStatus)


class RecoveryPlanRecord(Base):
    __tablename__ = "recovery_plans"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID]
    case_id: Mapped[UUID]
    revision: Mapped[int] = mapped_column(Integer)
    content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    fingerprint: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20))
    proposed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    approval: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    endorsements: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    violations: Mapped[list[str]] = mapped_column(JSONB)
    status_reason: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer)

    __table_args__ = (
        UniqueConstraint("tenant_id", "case_id"),  # one plan per case, revised in place
        CheckConstraint(f"status IN ({_STATUSES})", name="status_valid"),
        CheckConstraint("(status = 'approved') = (approval IS NOT NULL)", name="approval_present"),
        # The database refuses an approval that is not for exactly this content.
        CheckConstraint(
            "approval IS NULL OR approval->>'fingerprint' = fingerprint",
            name="approval_matches_content",
        ),
        CheckConstraint("revision >= 1 AND version >= 0", name="counters_valid"),
    )


class SupplyHoldRecord(Base):
    __tablename__ = "supply_holds"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID]
    case_id: Mapped[UUID]
    kind: Mapped[str] = mapped_column(String(20))
    source_id: Mapped[str] = mapped_column(String(64))
    product_id: Mapped[str] = mapped_column(String(64))
    order_id: Mapped[str] = mapped_column(String(64))
    quantity: Mapped[Decimal] = mapped_column(Numeric)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_positive"),
        Index(
            "ix_supply_holds_active",
            "tenant_id",
            "expires_at",
            postgresql_where="released_at IS NULL",
        ),
        Index("ix_supply_holds_case", "tenant_id", "case_id"),
    )
