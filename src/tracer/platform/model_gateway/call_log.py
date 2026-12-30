"""Every model call, for cost and reliability. Metadata only: prompts may quote customers."""

from dataclasses import asdict, dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, DateTime, Identity, Index, Integer, String, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from tracer.platform.database.base import Base
from tracer.platform.model_gateway.gateway import ModelCall


class ModelCallRecord(Base):
    __tablename__ = "model_calls"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    tenant_id: Mapped[UUID | None]
    case_id: Mapped[UUID | None]
    task: Mapped[str] = mapped_column(String(40))
    prompt_version: Mapped[int] = mapped_column(Integer)
    provider: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(100))
    tokens_in: Mapped[int] = mapped_column(Integer)
    tokens_out: Mapped[int] = mapped_column(Integer)
    milliseconds: Mapped[int] = mapped_column(Integer)
    outcome: Mapped[str] = mapped_column(String(40))

    __table_args__ = (
        Index("ix_model_calls_at", "at"),
        Index("ix_model_calls_tenant_at", "tenant_id", "at"),
    )


@dataclass(frozen=True, slots=True)
class ModelUsage:
    task: str
    model: str
    outcome: str
    calls: int
    tokens: int
    average_milliseconds: int


class SqlAlchemyModelCallLog:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = session_factory

    async def record(self, call: ModelCall) -> None:
        async with self._sessions.begin() as session:
            session.add(ModelCallRecord(**asdict(call)))

    async def usage(self, tenant_id: UUID, since: datetime) -> list[ModelUsage]:
        """What the models did for one tenant, per task and outcome."""
        row = ModelCallRecord
        async with self._sessions() as session:
            rows = await session.execute(
                select(
                    row.task, row.model, row.outcome, func.count(),
                    func.sum(row.tokens_in + row.tokens_out), func.avg(row.milliseconds),
                )
                .where(row.tenant_id == tenant_id, row.at >= since)
                .group_by(row.task, row.model, row.outcome)
                .order_by(row.task, row.model, row.outcome)
            )  # fmt: skip
            return [ModelUsage(t, m, o, n, int(s), round(a)) for t, m, o, n, s, a in rows]

    async def tokens_since(self, moment: datetime) -> int:
        async with self._sessions() as session:
            total = await session.scalar(
                select(
                    func.coalesce(
                        func.sum(ModelCallRecord.tokens_in + ModelCallRecord.tokens_out), 0
                    )
                ).where(ModelCallRecord.at >= moment)
            )
        return int(total or 0)
