"""Integration tests run against a real PostgreSQL test database.

They are skipped when TEST_DATABASE_URL is not set, and they refuse to run against any
database whose name does not end in ``_test``: these tests drop the whole schema, and a
typo in an environment variable must never be able to do that to real data.

``pytest -n 4`` runs them in parallel: every xdist worker gets its own database
(``tracer_gw0_test`` ...), created on first use, so workers never see each other's rows.
"""

import asyncio
from collections.abc import AsyncIterator

import httpx2
import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tests.support import ALEMBIC_INI, MIGRATIONS_DIR, T0, make_settings
from tests.world import SIMULATOR_TOKEN, Api, World
from tracer.bootstrap.composition_root import build_container
from tracer.entrypoints.http.app import create_app
from tracer.entrypoints.simulator.app import create_simulator
from tracer.platform.configuration.settings import ENV_FILE
from tracer.platform.database.engine import create_engine, create_session_factory
from tracer.platform.database.migrations import current_revision, head_revision
from tracer.platform.database.tenancy import every_tenant, work_for
from tracer.shared.clock import FrozenClock
from tracer.shared.identifiers import TenantId

REQUIRED_SUFFIX = "_test"


class _TestEnvironment(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE, env_file_encoding="utf-8-sig", extra="ignore"
    )
    test_database_url: SecretStr | None = None


async def _ensure_database(base_url: str, name: str) -> None:
    engine = create_async_engine(base_url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            known = await connection.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": name}
            )
            if known is None:
                await connection.execute(text(f'CREATE DATABASE "{name}"'))
    finally:
        await engine.dispose()


class _SecretUrl(str):
    """pytest prints fixture values when a test fails; this one contains a password."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "<database url>"


@pytest.fixture(scope="session")
def test_database_url(worker_id: str) -> str:
    url = _TestEnvironment().test_database_url
    if url is None:
        pytest.skip("TEST_DATABASE_URL is not set")
    value = url.get_secret_value()
    database = make_url(value).database or ""
    if not database.endswith(REQUIRED_SUFFIX):
        pytest.fail(f"refusing to run: test database name must end in {REQUIRED_SUFFIX!r}")
    if worker_id == "master":  # not running in parallel
        return _SecretUrl(value)
    own = f"{database.removesuffix(REQUIRED_SUFFIX)}_{worker_id}{REQUIRED_SUFFIX}"
    asyncio.run(_ensure_database(value, own))
    return _SecretUrl(make_url(value).set(database=own).render_as_string(hide_password=False))


@pytest.fixture
def alembic_config(test_database_url: str) -> Config:
    config = Config(str(ALEMBIC_INI))
    config.attributes["database_url"] = test_database_url
    config.attributes["configure_logger"] = False
    return config


@pytest.fixture
async def engine(test_database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(make_settings(database_url=test_database_url))
    yield engine
    await engine.dispose()


async def migrate(config: Config, revision: str) -> None:
    """Run an Alembic command off the event loop (Alembic starts its own loop)."""
    if revision == "base":
        await asyncio.to_thread(command.downgrade, config, "base")
    else:
        await asyncio.to_thread(command.upgrade, config, revision)


@pytest.fixture
async def migrated(alembic_config: Config, engine: AsyncEngine) -> None:
    if await current_revision(engine) != head_revision(MIGRATIONS_DIR):
        await migrate(alembic_config, "head")


# Every table the application writes. Each test that uses `sessions` starts from empty tables.
APPLICATION_TABLES = (
    "workflow_runs, workflow_steps, case_analyses, model_calls, data_imports, table_mappings, "
    "execution_attempts, recovery_plans, supply_holds, episodes, passages, "
    "tenant_policies, api_tokens, tenants, "
    "outbox_events, processed_events, disruption_cases, inbox_messages, source_documents, "
    "graph_edge_evidence, graph_edges, graph_node_merges, graph_node_aliases, "
    "graph_node_identifiers, graph_nodes, "
    "ontology_relation_types, ontology_entity_types, ontology_packages"
)
# TRUNCATE is deliberately not blocked by the ontology immutability triggers (row-level
# UPDATE/DELETE only), which is what lets each test start from empty tables.


@pytest.fixture
async def sessions(engine: AsyncEngine, migrated: None) -> async_sessionmaker[AsyncSession]:
    async with engine.begin() as connection:
        await connection.execute(text(f"TRUNCATE {APPLICATION_TABLES}"))
    return create_session_factory(engine)


@pytest.fixture
async def newcomer(
    sessions: async_sessionmaker[AsyncSession], test_database_url: str
) -> AsyncIterator[World]:
    """A company that has just been created: nothing is known of it yet."""
    tenant = TenantId.new()
    client = httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=create_simulator(SIMULATOR_TOKEN)),
        base_url="http://simulator",
    )
    settings = make_settings(
        database_url=test_database_url,
        connectors=[
            {
                "tenant_id": str(tenant),
                "target": t,
                "base_url": "http://simulator",
                "token": SIMULATOR_TOKEN,
            }
            for t in ("erp", "wms")
        ],
    )
    container = build_container(settings, FrozenClock(T0), connector_client=client)
    with every_tenant():
        await container.ontology_registry.adopt_core(tenant, namespace="nwi", published_by="tests")
    await container.access.create_tenant("Northwind Industrial", tenant)
    work_for(tenant.value)  # from here on, every test sees the database as this tenant does
    yield World(container, client, tenant)
    await container.aclose()


@pytest.fixture
async def world(newcomer: World) -> World:
    await newcomer.load_company()
    return newcomer


async def _over_http(world: World) -> AsyncIterator[Api]:
    transport = httpx2.ASGITransport(app=create_app(world.container))
    async with httpx2.AsyncClient(transport=transport, base_url="http://tracer") as client:
        yield Api(world, client)


@pytest.fixture
async def api(world: World) -> AsyncIterator[Api]:
    async for api in _over_http(world):
        yield api


@pytest.fixture
async def new_api(newcomer: World) -> AsyncIterator[Api]:
    async for api in _over_http(newcomer):
        yield api
