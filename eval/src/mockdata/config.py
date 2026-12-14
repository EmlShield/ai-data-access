"""Settings for the mock data generator.

Changing anything in this file (or in dataset.json) changes the generated data. Then
GENERATOR_VERSION goes up, and reference SQL written against the old data must be re-run (ADR-005).
"""

import json
from datetime import datetime, timedelta
from pathlib import Path

GENERATOR_VERSION = "1.0.0"  # 1.0.0: the reference SQL (eval/dev_set/) is written against this data

SEED = 20261202

# The dataset's fixed clock (ADR-005 Amendment 1). All times are UTC.
# The two values live in dataset.json at the top of the repo, so the AI layer (TypeScript) reads the
# same ones (ADR-005 Amendment 3). DATASET_NOW is "now": reference SQL and the AI layer's prompt use
# this value, never the database's NOW().
DATASET_FILE = Path(__file__).resolve().parents[3] / "dataset.json"


def _utc_time(text: str) -> datetime:
    """Reads one time from dataset.json and refuses anything that isn't UTC."""
    value = datetime.fromisoformat(text)
    if value.utcoffset() != timedelta(0):
        raise ValueError(f"{DATASET_FILE.name}: {text!r} must be in UTC (end it with Z)")
    return value


_window = json.loads(DATASET_FILE.read_text(encoding="utf-8"))
READINGS_START = _utc_time(_window["readings_start"])
DATASET_NOW = _utc_time(_window["dataset_now"])

# Customers with a skewed spread (ADR-005): a few large customers with 10+ buildings,
# the rest small with 1-2 buildings.
LARGE_CUSTOMER_BUILDINGS = (12, 10)
SMALL_CUSTOMERS = 18
SMALL_CUSTOMER_SHARE_WITH_TWO_BUILDINGS = 0.25

# Some customers put more sensors in each unit than others (ADR-005: "it depends on the customer").
SHARE_OF_CUSTOMERS_WITH_MANY_SENSORS = 0.3

# What happens to each sensor (ADR-005 "Realism"). The rest are normal: they send until DATASET_NOW.
SHARE_SENSORS_OFFLINE = 0.04  # stopped sending, is_online = false
SHARE_SENSORS_ONLINE_BUT_SILENT = 0.03  # deliberate mess: is_online = true, but no data for 3+ days
SHARE_SENSORS_WITH_GAPS = 0.25  # deliberate mess: periods with no readings

# Damp units (poor ventilation): higher humidity, so higher mould risk. More likely in old buildings
# that were never renovated, so "compare with similar buildings" has a pattern to find.
SHARE_UNITS_DAMP = 0.08
DAMP_FACTOR_OLD_UNRENOVATED = 2.5  # buildings from before 1940, never renovated

# Real Danish postcodes (public data). Large customers own buildings in 3 of them, small ones in 1.
POSTCODES = (
    "1050", "2100", "2200", "2300", "2500", "2800", "3400", "4000",
    "5000", "6000", "7100", "8000", "8200", "9000", "9200",
)
