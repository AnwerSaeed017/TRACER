from datetime import datetime
from typing import Any, Final
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    Identity,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from tracer.modules.orchestration.application.runner import RunStatus
from tracer.platform.database.base import Base

_STATUSES = ", ".join(repr(s.value) for s in RunStatus)


class WorkflowRunRecord(Base):
    __tablename__ = "workflow_runs"

    case_id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID]
    status: Mapped[str] = mapped_column(String(10))
    wakes: Mapped[int] = mapped_column(Integer)
    handled: Mapped[int] = mapped_column(Integer, server_default="0")
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    claim_token: Mapped[UUID | None]
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(f"status IN ({_STATUSES})", name="status_valid"),
        CheckConstraint("handled <= wakes AND attempts >= 0", name="counters_valid"),
        CheckConstraint(
            "(claim_token IS NULL) = (lease_expires_at IS NULL)", name="claim_has_lease"
        ),
        Index("ix_workflow_runs_due", "due_at", postgresql_where=text("handled < wakes")),
        Index("ix_workflow_runs_tenant_status", "tenant_id", "status"),
    )


class WorkflowStepRecord(Base):
    """What was done, when and for how long: the case's audit trail."""

    __tablename__ = "workflow_steps"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    tenant_id: Mapped[UUID]
    case_id: Mapped[UUID]
    step: Mapped[str] = mapped_column(String(20))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    result: Mapped[str] = mapped_column(Text)
    failed: Mapped[bool] = mapped_column(Boolean)

    __table_args__ = (Index("ix_workflow_steps_case", "tenant_id", "case_id", "id"),)


# The analysis without its bulky parts, in the same shape.
BRIEF: Final = (
    "sections - '{options,situation,evidence,explanation,diagnosis,similar}'::text[] "
    "#- '{impact,orders}' #- '{proposal,flows}' #- '{proposal,actions}' "
    "#- '{proposal,likely,orders}'"
)


class CaseAnalysisRecord(Base):
    """What a person sees about a case, by section. Derived: running the steps again rebuilds it."""

    __tablename__ = "case_analyses"

    case_id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[UUID]
    sections: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # Kept by PostgreSQL. A large case is a megabyte, and reading any part of it unpacks it all.
    brief: Mapped[dict[str, Any]] = mapped_column(JSONB, Computed(BRIEF, persisted=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_case_analyses_tenant", "tenant_id"),)
