from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on, insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tracer.modules.knowledge.adapters.persistence.graph_models import TableMappingRecord
from tracer.modules.knowledge.application.table_imports import SavedMapping
from tracer.modules.knowledge.domain.tables.mapping import TableMapping
from tracer.shared.identifiers import TenantId


class SqlAlchemyMappingStore:
    """Single-statement operations, each in its own transaction."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = session_factory

    async def latest(self, tenant_id: TenantId) -> list[SavedMapping]:
        row = TableMappingRecord
        async with self._sessions() as session:
            rows = await session.scalars(
                select(row)
                .where(row.tenant_id == tenant_id.value)
                .ext(distinct_on(row.source_system, row.table_key))
                .order_by(row.source_system, row.table_key, row.version.desc())
            )
            return [
                SavedMapping(
                    r.source_system,
                    r.table_key,
                    r.version,
                    TableMapping.from_json(r.content),
                    r.created_at,
                    r.created_by,
                )
                for r in rows
            ]

    async def add(self, tenant_id: TenantId, mapping: SavedMapping) -> bool:
        async with self._sessions.begin() as session:
            added = await session.scalar(
                insert(TableMappingRecord)
                .values(
                    tenant_id=tenant_id.value,
                    source_system=mapping.source_system,
                    table_key=mapping.table,
                    version=mapping.version,
                    content=mapping.mapping.to_json(),
                    created_at=mapping.saved_at,
                    created_by=mapping.saved_by,
                )
                .on_conflict_do_nothing()
                .returning(TableMappingRecord.version)
            )
        return added is not None
