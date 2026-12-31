"""The async engine (a connection pool) and the session factory built on it.

Creating an engine does not connect; the first connection is opened on first use. That is
why the application can start, report "not ready", and recover when the database comes
back, instead of crashing at import time.
"""

import socket
from typing import Final

from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tracer.platform.configuration.settings import Settings

APPLICATION_NAME = "tracer"
# The connection was lost, the server is starting or stopping, or it only answers questions now.
_AWAY: Final = ("08", "57P01", "57P02", "57P03", "25006")


def create_engine(settings: Settings) -> AsyncEngine:
    return create_async_engine(
        settings.database_url.get_secret_value(),
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_pool_size,
        pool_pre_ping=True,  # replace connections the server closed while they sat idle
        connect_args={
            "timeout": settings.database_connect_timeout_seconds,
            "server_settings": {
                "application_name": APPLICATION_NAME,  # visible in pg_stat_activity
                "statement_timeout": str(settings.database_statement_timeout_ms),
                "timezone": "UTC",
            },
        },
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    # expire_on_commit=False: after commit, objects keep their loaded values instead of
    # triggering a lazy reload, which under asyncio would be an implicit, failing I/O call.
    return async_sessionmaker(engine, expire_on_commit=False)


def libpq_url(url: str) -> str:
    """The same database for a driver built on libpq, which spells two things differently:
    several servers are one list, and ``ssl`` is called ``sslmode``."""
    parsed = make_url(url)
    query = dict(parsed.query)
    if "ssl" in query:
        query["sslmode"] = query.pop("ssl")
    if isinstance(servers := query.get("host"), tuple):
        named = [server.partition(":") for server in servers]
        query["host"] = ",".join(host for host, _, _ in named)
        query["port"] = ",".join(port or "5432" for _, _, port in named)
    plain = parsed.set(drivername="postgresql", query=query)
    return plain.render_as_string(hide_password=False)


def is_away(error: BaseException) -> bool:
    """The database cannot be reached or cannot store anything at the moment, e.g. while another
    server takes over: nothing is wrong with what was asked, and it may be asked again."""
    if isinstance(error, DBAPIError):
        code = str(getattr(error.orig, "sqlstate", None) or "")
        return error.connection_invalidated or code.startswith(_AWAY)
    return isinstance(error, (ConnectionError, TimeoutError, socket.gaierror))
