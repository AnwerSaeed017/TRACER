"""Tenant isolation inside the database, behind the ``WHERE tenant_id = ...`` of every query.

Each transaction of a guarded session starts by taking the role ``tracer_tenant`` and naming the
tenant it works for; both end with the transaction. Row-level security (migration 0013) then
hides every other tenant's rows from that role. A query that forgets its filter finds nothing
foreign, and a transaction for which nobody named a tenant finds nothing at all.

The tenant is named where the caller is identified (a token, a webhook signature, a claimed event
or run), not by the code that runs the query, so one mistake cannot disable both checks.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Final
from uuid import UUID

from sqlalchemy import Connection, event, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session

TENANT_ROLE: Final = "tracer_tenant"
_EVERY_TENANT: Final = "*"
_tenant: ContextVar[str] = ContextVar("database_tenant", default="")
_ENTER = text(
    "SELECT set_config('role', :role, true), set_config('tracer.tenant_id', :tenant, true)"
)


def work_for(tenant_id: UUID) -> None:
    """Name the tenant for the rest of this task, e.g. a request whose caller is now known."""
    _tenant.set(str(tenant_id))


@contextmanager
def tenant_scope(tenant_id: UUID) -> Iterator[None]:
    with _scope(str(tenant_id)):
        yield


@contextmanager
def every_tenant() -> Iterator[None]:
    """For the operator's own tools (onboarding, publishing the core ontology) and for upkeep that
    reads no rows, never for what a request asks."""
    with _scope(_EVERY_TENANT):
        yield


@contextmanager
def _scope(tenant: str) -> Iterator[None]:
    token = _tenant.set(tenant)
    try:
        yield
    finally:
        _tenant.reset(token)


class _GuardedSession(Session):
    pass


@event.listens_for(_GuardedSession, "after_begin")
def _enter(_session: Session, _transaction: Any, connection: Connection) -> None:
    tenant = _tenant.get()
    if tenant != _EVERY_TENANT:
        connection.execute(_ENTER, {"role": TENANT_ROLE, "tenant": tenant})


def create_guarded_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False, sync_session_class=_GuardedSession)
