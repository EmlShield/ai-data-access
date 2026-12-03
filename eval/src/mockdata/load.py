"""Fills the mock database with the generated data. Run with: python -m mockdata

Connects as db_owner (the owner of the tables), never as ai_reader, which can't write.
Everything runs in one transaction: empty the tables, then load them. If anything fails, nothing is
half-loaded, and running it again gives the same data.

COPY (PostgreSQL's bulk load) is used instead of one INSERT per row. The readings are streamed
straight from the Python generator into COPY, so the ~3 million rows are never held in memory.
"""

import os
import time
from collections.abc import Iterable
from pathlib import Path

import psycopg

from mockdata import config
from mockdata.readings import generate_readings, generate_sensor_plans
from mockdata.structure import generate_structure

ENV_FILE = Path(__file__).resolve().parents[3] / ".env"  # the .env next to compose.yaml
TABLES = ("customer", "building", "unit", "sensor", "reading")  # parents before children
ID_COLUMNS = {"customer": "customer_id", "building": "building_id", "unit": "unit_id",
              "sensor": "sensor_id"}


PASSWORD_VARIABLES = {"db_owner": "OWNER_PASSWORD", "ai_reader": "READER_PASSWORD"}


def connection_settings(user: str = "db_owner") -> dict[str, str]:
    """Settings for connecting as db_owner or ai_reader.
    Environment variables first (CI), then the .env file (local)."""
    from_file = _read_env_file(ENV_FILE)

    def setting(name: str, default: str | None = None) -> str | None:
        return os.environ.get(name) or from_file.get(name) or default

    password_variable = PASSWORD_VARIABLES[user]
    password = setting(password_variable)
    if not password:
        raise SystemExit(f"{password_variable} is not set. Copy .env.example to .env (see README).")
    return {
        "host": setting("DB_HOST", "localhost"),
        "port": setting("DB_PORT", "5432"),
        "dbname": "mockdb",
        "user": user,
        "password": password,
    }


def load(conn: psycopg.Connection, seed: int = config.SEED) -> None:
    structure = generate_structure(seed)
    plans = generate_sensor_plans(structure, seed)

    with conn.transaction(), conn.cursor() as cur:
        cur.execute("TRUNCATE " + ", ".join(TABLES))
        _copy(cur, "customer", ("customer_id", "name"),
              ((c.customer_id, c.name) for c in structure.customers))
        _copy(cur, "building",
              ("building_id", "customer_id", "building_type", "area_m2", "year_built",
               "renovation_year", "number_of_rooms", "heating_type", "postcode"),
              ((b.building_id, b.customer_id, b.building_type, b.area_m2, b.year_built,
                b.renovation_year, b.number_of_rooms, b.heating_type, b.postcode)
               for b in structure.buildings))
        _copy(cur, "unit", ("unit_id", "building_id", "unit_type", "name"),
              ((u.unit_id, u.building_id, u.unit_type, u.name) for u in structure.units))
        _copy(cur, "sensor",
              ("sensor_id", "unit_id", "placement", "is_online", "battery_pct", "last_data_at"),
              ((p.sensor.sensor_id, p.sensor.unit_id, p.sensor.placement, p.is_online,
                p.battery_pct, p.last_data_at) for p in plans))
        _copy(cur, "reading",
              ("sensor_id", "measured_at", "temperature_c", "humidity_pct", "co2_ppm",
               "mould_risk_pct"),
              ((r.sensor_id, r.measured_at, r.temperature_c, r.humidity_pct, r.co2_ppm,
                r.mould_risk_pct) for p in plans for r in generate_readings(p, seed)))

        # The IDs were set by the generator, so move each ID counter past the highest ID.
        for table, column in ID_COLUMNS.items():
            cur.execute(
                f"SELECT setval(pg_get_serial_sequence('{table}', '{column}'), max({column})) "
                f"FROM {table}"
            )

    # Fresh statistics for the query planner, so response-time measurements don't depend on
    # whether PostgreSQL's background job has got round to it yet.
    conn.execute("ANALYZE")


def row_counts(conn: psycopg.Connection) -> dict[str, int]:
    return {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in TABLES}


def main() -> None:
    settings = connection_settings()
    window = f"{config.READINGS_START:%Y-%m-%d %H:%M} to {config.DATASET_NOW:%Y-%m-%d %H:%M} UTC"
    print(f"Generator {config.GENERATOR_VERSION}, seed {config.SEED}, readings {window}")
    print(f"Loading into {settings['dbname']} on {settings['host']}:{settings['port']} ...")
    started = time.perf_counter()
    with psycopg.connect(**settings, autocommit=True) as conn:
        load(conn)
        counts = row_counts(conn)
    for table, count in counts.items():
        print(f"  {table:<9} {count:>10,}")
    print(f"Done in {time.perf_counter() - started:.0f} s")


def _copy(cur: psycopg.Cursor, table: str, columns: tuple[str, ...], rows: Iterable[tuple]) -> None:
    with cur.copy(f"COPY {table} ({', '.join(columns)}) FROM STDIN") as copy:
        for row in rows:
            copy.write_row(row)


def _read_env_file(path: Path) -> dict[str, str]:
    """KEY=value lines; blank lines and # comments are skipped. Missing file = no values."""
    if not path.exists():
        return {}
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values
