from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from tracer.modules.execution.domain.values import AttemptStatus, TargetSystem
from tracer.platform.database.base import Base

_STATUSES = ", ".join(repr(s.value) for s in AttemptStatus)
_TARGETS = ", ".join(repr(t.value) for t in TargetSystem)


class ExecutionAttemptRecord(Base):
    __tablename__ = "execution_attempts"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID]
    plan_id: Mapped[UUID]
    plan_fingerprint: Mapped[str] = mapped_column(String(64))
    action_index: Mapped[int] = mapped_column(Integer)
    target: Mapped[str] = mapped_column(String(10))
    operation: Mapped[str] = mapped_column(String(100))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    reversible: Mapped[bool] = mapped_column(Boolean)
    idempotency_key: Mapped[str] = mapped_column(String(32), unique=True)
    status: Mapped[str] = mapped_column(String(20))
    tries: Mapped[int] = mapped_column(Integer)
    max_tries: Mapped[int] = mapped_column(Integer)
    external_reference: Mapped[str | None] = mapped_column(String(200))
    last_failure: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer)

    __table_args__ = (
        # One attempt per approved action, whoever prepares it and however often.
        UniqueConstraint(
            "tenant_id",
            "plan_id",
            "plan_fingerprint",
            "action_index",
            name="uq_execution_attempts_action",
        ),
        CheckConstraint(f"status IN ({_STATUSES})", name="status_valid"),
        CheckConstraint(f"target IN ({_TARGETS})", name="target_valid"),
        CheckConstraint(
            "(status IN ('committed', 'compensated')) = (external_reference IS NOT NULL)",
            name="applied_has_reference",
        ),
    )
