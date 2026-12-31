"""The application talks to PostgreSQL through two drivers that read addresses differently."""

import pytest
from psycopg.conninfo import conninfo_to_dict

from tracer.platform.database.engine import libpq_url


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("u:p%40ss@db:5432/tracer", {"host": "db", "port": 5432, "password": "p@ss"}),
        ("u:p@db/tracer?ssl=require", {"host": "db", "sslmode": "require"}),
        (
            "u:p@/tracer?host=one:5432&host=two:5433&target_session_attrs=read-write",
            {"host": "one,two", "port": "5432,5433", "target_session_attrs": "read-write"},
        ),
    ],
)
def test_the_same_database_for_both_drivers(url: str, expected: dict[str, object]) -> None:
    read = conninfo_to_dict(libpq_url(f"postgresql+asyncpg://{url}"))
    assert {k: str(read[k]) for k in expected} == {k: str(v) for k, v in expected.items()}
    assert (read["dbname"], read["user"]) == ("tracer", "u")
