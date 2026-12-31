from collections.abc import Mapping
from datetime import datetime
from typing import Final

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tracer.modules.knowledge.adapters.persistence.graph_models import DataImportRecord
from tracer.platform.database.tenancy import every_tenant
from tracer.shared.identifiers import TenantId

_COUNT: Final = text(
    "ANALYZE graph_nodes, graph_node_identifiers, graph_node_aliases, graph_edges, "
    "graph_edge_evidence"
)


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

    async def much_is_new(self) -> None:
        """PostgreSQL counts by itself within a minute. Until then it takes a company it has never
        seen for one without rows, and compares each of its rows with each other one: a search for
        a name ran into the time limit. Counting is reserved for the owner of the tables, who sees
        every company; the statement is fixed and returns nothing."""
        with every_tenant():
            async with self._sessions.begin() as session:
                await session.execute(_COUNT)

    async def data_as_of(self, tenant_id: TenantId) -> Mapping[str, datetime]:
        async with self._sessions() as session:
            rows = await session.scalars(
                select(DataImportRecord).where(DataImportRecord.tenant_id == tenant_id.value)
            )
            return {r.source_system: r.as_of for r in rows}
