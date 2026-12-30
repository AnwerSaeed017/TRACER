"""The second lock: even a query that forgets its tenant cannot see another tenant's rows."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.support import T0
from tracer.platform.database.tenancy import (
    TENANT_ROLE,
    create_guarded_session_factory,
    every_tenant,
    tenant_scope,
)

ACME, OTHER = uuid4(), uuid4()
type Sessions = async_sessionmaker[AsyncSession]


async def _add(sessions: Sessions, tenant: UUID) -> None:
    async with sessions.begin() as session:
        await session.execute(
            text("INSERT INTO data_imports VALUES (:tenant, 'erp', :at)"),
            {"tenant": tenant, "at": T0},
        )


async def _everything(sessions: Sessions) -> set[UUID]:
    """The mistake this protects against: no WHERE."""
    async with sessions() as session:
        return set(await session.scalars(text("SELECT tenant_id FROM data_imports")))


@pytest.fixture
async def guarded(sessions: Sessions, engine: AsyncEngine) -> Sessions:
    await _add(sessions, ACME)
    await _add(sessions, OTHER)
    return create_guarded_session_factory(engine)


async def test_a_query_without_a_filter_sees_one_tenant(guarded: Sessions) -> None:
    with tenant_scope(ACME):
        assert await _everything(guarded) == {ACME}
    with tenant_scope(OTHER):
        assert await _everything(guarded) == {OTHER}


async def test_without_a_named_tenant_nothing_is_visible(guarded: Sessions) -> None:
    with tenant_scope(ACME):
        pass  # the scope has ended
    assert await _everything(guarded) == set()


async def test_the_operators_tools_see_everything(guarded: Sessions) -> None:
    with every_tenant():
        assert await _everything(guarded) == {ACME, OTHER}


async def test_nobody_can_write_or_change_rows_of_another_tenant(guarded: Sessions) -> None:
    with tenant_scope(ACME):
        with pytest.raises(DBAPIError, match="row-level security"):
            await _add(guarded, uuid4())
        async with guarded.begin() as session:
            await session.execute(text("UPDATE data_imports SET source_system = 'taken'"))
            await session.execute(text("DELETE FROM data_imports"))
    with every_tenant():
        assert await _everything(guarded) == {OTHER}


async def test_the_role_does_not_stick_to_the_pooled_connection(
    guarded: Sessions, sessions: Sessions
) -> None:
    with tenant_scope(ACME):
        await _everything(guarded)
    assert await _everything(sessions) == {ACME, OTHER}


async def test_every_table_of_a_tenant_is_protected(engine: AsyncEngine, migrated: None) -> None:
    """Fails for a new table until its migration adds a policy."""
    async with engine.connect() as connection:
        unprotected = await connection.scalars(
            text("""
                SELECT c.relname FROM pg_class c
                JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'tenant_id'
                WHERE c.relkind = 'r' AND c.relnamespace = 'public'::regnamespace
                  AND NOT (c.relrowsecurity AND EXISTS (
                      SELECT FROM pg_policies p WHERE p.tablename = c.relname
                        AND :role = ANY (p.roles)))
            """),
            {"role": TENANT_ROLE},
        )
        assert set(unprotected) == set()
