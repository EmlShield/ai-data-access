"""Settings for the mock data generator.

Changing anything in this file changes the generated data. Then GENERATOR_VERSION goes up, and
reference SQL written against the old data must be re-run (ADR-005).
"""

from datetime import UTC, datetime

GENERATOR_VERSION = "0.1.0"  # becomes 1.0.0 when the reference SQL is written against the data

SEED = 20261202

# The dataset's fixed clock (ADR-005 Amendment 1). All times are UTC.
# DATASET_NOW is the one source for "now": reference SQL and the AI layer's prompt use this value,
# never the database's NOW().
READINGS_START = datetime(2026, 6, 1, 0, 0, tzinfo=UTC)
DATASET_NOW = datetime(2026, 11, 30, 23, 0, tzinfo=UTC)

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
