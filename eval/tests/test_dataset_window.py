"""The dataset's fixed time window is read from dataset.json (ADR-005 Amendments 1 and 3).

The expected times are written out here, outside the code, like the fixed numbers in
test_database.py: if dataset.json changes, these tests fail on purpose.
"""

from datetime import UTC, datetime

import pytest

from mockdata import config


def test_window_is_read_from_dataset_json():
    assert config.DATASET_FILE.name == "dataset.json"
    assert config.DATASET_FILE.is_file()


def test_window_has_the_fixed_values():
    assert config.READINGS_START == datetime(2026, 6, 1, 0, 0, tzinfo=UTC)
    assert config.DATASET_NOW == datetime(2026, 11, 30, 23, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    "text",
    [
        "2026-11-30T23:00:00+01:00",  # another time zone
        "2026-11-30T23:00:00",  # no time zone at all
    ],
)
def test_times_that_are_not_utc_are_refused(text):
    with pytest.raises(ValueError, match="UTC"):
        config._utc_time(text)
