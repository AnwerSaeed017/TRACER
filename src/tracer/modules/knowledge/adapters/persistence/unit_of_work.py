from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tracer.modules.knowledge.adapters.persistence.assertion_repository import (
    SqlAlchemyAssertionRepository,
)
from tracer.modules.knowledge.adapters.persistence.graph_repository import (
    SqlAlchemyGraphNodeRepository,
)
from tracer.modules.knowledge.adapters.persistence.repository import SqlAlchemyOntologyRepository
from tracer.platform.database.unit_of_work import SqlAlchemyUnitOfWork
from tracer.platform.messaging.envelope import MessageContext
from tracer.platform.messaging.outbox import OutboxWriter
from tracer.shared.clock import Clock


class SqlAlchemyOntologyUnitOfWork(SqlAlchemyUnitOfWork):
    @property
    def ontology(self) -> SqlAlchemyOntologyRepository:
        return SqlAlchemyOntologyRepository(self.session)


class SqlAlchemyGraphUnitOfWork(SqlAlchemyUnitOfWork):
    """One transaction in which nodes are read and written and their events recorded."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        clock: Clock,
        context: MessageContext | None = None,
    ) -> None:
        super().__init__(session_factory)
        self._clock = clock
        self._context = context or MessageContext()

    @property
    def nodes(self) -> SqlAlchemyGraphNodeRepository:
        return SqlAlchemyGraphNodeRepository(
            self.session, OutboxWriter(self.session, self._clock, self._context), self.track
        )

    @property
    def assertions(self) -> SqlAlchemyAssertionRepository:
        return SqlAlchemyAssertionRepository(self.session)
