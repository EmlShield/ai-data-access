"""Tests against the real, loaded mock database (start it and run python -m mockdata first).

1. The data is identical: row counts and exact sums against fixed numbers (ADR-005).
2. The deliberate messes are there, counted from the dataset's fixed "now".
3. ai_reader can read, and every kind of write fails (ADR-004: the read-only user is the guarantee).
4. ai_reader's queries are stopped after 10 seconds (basic protection, MAS-23).

Without a database these tests are skipped, so the other tests still run locally.
With REQUIRE_DB=1 (set in CI) they fail instead, so CI can't go green without the database.
"""

import os
from decimal import Decimal
from functools import cache

import psycopg
import pytest
from psycopg import errors

from mockdata import config
from mockdata.load import connection_settings

# Fixed numbers from generator 0.1.0 (measured 2026-12-03). If the generator changes, these tests
# fail: then raise GENERATOR_VERSION, update the numbers, and re-run the reference SQL (ADR-005).
EXPECTED_VERSION = "0.1.0"
EXPECTED_ROWS = {
    "customer": 20,
    "building": 47,
    "unit": 353,
    "sensor": 724,
    "reading": 3_099_033,
}
EXPECTED_READING_SUMS = (
    Decimal("69866428.7"),  # temperature_c
    Decimal("175106696.8"),  # humidity_pct
    1_626_491_313,  # co2_ppm
    Decimal("6148682.6"),  # mould_risk_pct
)
EXPECTED_OFFLINE = 30
EXPECTED_ONLINE_BUT_SILENT = 31
EXPECTED_NEVER_RENOVATED = 22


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


# 1. The data is identical


def test_generator_version_matches_the_fixed_numbers():
    assert config.GENERATOR_VERSION == EXPECTED_VERSION


@pytest.mark.parametrize("table", EXPECTED_ROWS)
def test_row_counts(owner, table):
    assert owner.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == EXPECTED_ROWS[table]


def test_reading_sums(owner):
    sums = owner.execute(
        "SELECT sum(temperature_c), sum(humidity_pct), sum(co2_ppm), sum(mould_risk_pct) "
        "FROM reading"
    ).fetchone()
    assert sums == EXPECTED_READING_SUMS


def test_readings_cover_the_fixed_window(owner):
    first, last = owner.execute("SELECT min(measured_at), max(measured_at) FROM reading").fetchone()
    assert (first, last) == (config.READINGS_START, config.DATASET_NOW)


# 2. The deliberate messes are there


def test_sensor_status_mess(owner):
    offline, silent = owner.execute(
        "SELECT count(*) FILTER (WHERE NOT is_online), "
        "       count(*) FILTER (WHERE is_online AND last_data_at <= %s - interval '3 days') "
        "FROM sensor",
        (config.DATASET_NOW,),
    ).fetchone()
    assert (offline, silent) == (EXPECTED_OFFLINE, EXPECTED_ONLINE_BUT_SILENT)


def test_never_renovated_buildings(owner):
    count = owner.execute("SELECT count(*) FROM building WHERE renovation_year IS NULL").fetchone()
    assert count[0] == EXPECTED_NEVER_RENOVATED


# 3. ai_reader can read, but not write


def test_reader_can_select(reader):
    count = reader.execute("SELECT count(*) FROM customer").fetchone()[0]
    assert count == EXPECTED_ROWS["customer"]


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO customer (name) VALUES ('test')",
        "UPDATE customer SET name = 'test'",
        "DELETE FROM reading",
        "TRUNCATE reading",
        "DROP TABLE reading",
        "CREATE TABLE test (i int)",
        "CREATE TEMP TABLE test (i int)",
    ],
)
def test_reader_cannot_write(reader, statement):
    # Blocked twice over: the transaction is read-only, and the privileges are missing.
    with pytest.raises((errors.ReadOnlySqlTransaction, errors.InsufficientPrivilege)):
        reader.execute(statement)


def test_reader_cannot_write_even_with_read_only_mode_switched_off(reader):
    # Read-only mode is only a setting the user can change. The missing privileges are what
    # actually block writes.
    reader.execute("SET default_transaction_read_only = off")
    with pytest.raises(errors.InsufficientPrivilege):
        reader.execute("INSERT INTO customer (name) VALUES ('test')")


# 4. ai_reader's queries have a time limit (basic protection, MAS-23)


def test_reader_has_a_10_second_time_limit(reader):
    assert reader.execute("SHOW statement_timeout").fetchone()[0] == "10s"


def test_reader_slow_query_is_stopped(reader):
    # Takes about 10 seconds: it proves the limit really stops a query,
    # not only that the setting exists.
    with pytest.raises(errors.QueryCanceled):
        reader.execute("SELECT pg_sleep(11)")
