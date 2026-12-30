from collections.abc import Mapping
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tracer.modules.knowledge.adapters.persistence.graph_models import DataImportRecord
from tracer.shared.identifiers import TenantId


class SqlAlchemyImportLog:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = session_factory

    async def completed(self, tenant_id: TenantId, source_system: str, as_of: datetime) -> None:
        row = insert(DataImportRecord).values(
            tenant_id=tenant_id.value, source_system=source_system, as_of=as_of
        )
        async with self._sessions.begin() as session:
            await session.execute(
                row.on_conflict_do_update(
                    index_elements=[DataImportRecord.tenant_id, DataImportRecord.source_system],
                    set_={"as_of": func.greatest(DataImportRecord.as_of, row.excluded.as_of)},
                )
            )

    async def data_as_of(self, tenant_id: TenantId) -> Mapping[str, datetime]:
        async with self._sessions() as session:
            rows = await session.scalars(
                select(DataImportRecord).where(DataImportRecord.tenant_id == tenant_id.value)
            )
            return {r.source_system: r.as_of for r in rows}
