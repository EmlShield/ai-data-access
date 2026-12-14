"""Database connections shared by the test files that need the loaded mock database.

pytest finds the fixtures in this file by itself and gives them to every test file in tests/.
Without a database those tests are skipped, so the other tests still run locally.
With REQUIRE_DB=1 (set in CI) they fail instead, so CI can't go green without the database.
"""

import os
from functools import cache

import psycopg
import pytest

from mockdata.load import connection_settings


@cache
def _why_no_database() -> str | None:
    """Tries to connect once per test run, so a missing database doesn't make every test wait."""
    try:
        with psycopg.connect(**connection_settings("db_owner"), connect_timeout=5):
            return None
    except (psycopg.OperationalError, SystemExit) as error:
        return str(error)


def _connect(user: str) -> psycopg.Connection:
    problem = _why_no_database()
    if problem and os.environ.get("REQUIRE_DB") == "1":
        pytest.fail(f"Database required (REQUIRE_DB=1) but not reachable: {problem}")
    if problem:
        pytest.skip(f"No database (start it with docker compose, see README): {problem}")
    return psycopg.connect(**connection_settings(user), autocommit=True)


@pytest.fixture(scope="module")
def owner():
    with _connect("db_owner") as conn:
        yield conn


@pytest.fixture
def reader():
    # A new connection per test, so one failed write can't affect the next test.
    with _connect("ai_reader") as conn:
        yield conn
