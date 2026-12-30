"""Builds the workflow runner: LangGraph with its checkpoints in PostgreSQL."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from tracer.bootstrap.composition_root import Container
from tracer.modules.orchestration.adapters.langgraph_flow import LangGraphFlow
from tracer.modules.orchestration.application.runner import WorkflowRunner

CHECKPOINT_SCHEMA = "langgraph"  # created by migration 0010


@asynccontextmanager
async def open_workflow_runner(container: Container) -> AsyncIterator[WorkflowRunner]:
    url = container.settings.database_url.get_secret_value()
    pool: AsyncConnectionPool[AsyncConnection[dict[str, Any]]] = AsyncConnectionPool(
        url.replace("postgresql+asyncpg://", "postgresql://", 1),
        min_size=1,
        max_size=2,
        open=False,
        check=AsyncConnectionPool.check_connection,  # replace connections the server closed
        kwargs={
            "autocommit": True,
            "prepare_threshold": 0,
            "row_factory": dict_row,
            "options": f"-c search_path={CHECKPOINT_SCHEMA}",
        },
    )
    async with pool:
        checkpoints = AsyncPostgresSaver(pool)
        await checkpoints.setup()
        yield WorkflowRunner(
            container.runs, LangGraphFlow(container.workflow, checkpoints), container.clock
        )
