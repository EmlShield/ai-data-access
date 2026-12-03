from datetime import timedelta
from itertools import pairwise
from statistics import mean

import pytest

from mockdata import config
from mockdata.readings import HOUR, SensorPlan, generate_readings, generate_sensor_plans
from mockdata.structure import generate_structure

# Generating all ~3 million readings takes about a minute, so these tests use a sample of sensors:
# the first 40, plus the first 10 of each kind of mess.
SAMPLE_SIZE = 40
SAMPLE_PER_MESS = 10


@pytest.fixture(scope="module")
def plans() -> list[SensorPlan]:
    return generate_sensor_plans(generate_structure())


@pytest.fixture(scope="module")
def sample(plans) -> dict[int, tuple[SensorPlan, list]]:
    chosen = (
        plans[:SAMPLE_SIZE]
        + [p for p in plans if p.kind == "offline"][:SAMPLE_PER_MESS]
        + [p for p in plans if p.kind == "online_but_silent"][:SAMPLE_PER_MESS]
        + [p for p in plans if p.gaps][:SAMPLE_PER_MESS]
    )
    return {p.sensor.sensor_id: (p, list(generate_readings(p))) for p in chosen}


def test_same_seed_gives_identical_plans_and_readings(plans, sample):
    assert generate_sensor_plans(generate_structure()) == plans
    for plan, readings in list(sample.values())[:5]:
        assert list(generate_readings(plan)) == readings


def test_different_seed_gives_different_readings(plans, sample):
    plan, readings = sample[plans[0].sensor.sensor_id]
    assert list(generate_readings(plan, seed=1)) != readings


def test_readings_are_hourly_inside_the_window(sample):
    for plan, readings in sample.values():
        times = [r.measured_at for r in readings]
        assert times[0] == config.READINGS_START
        assert times[-1] == plan.last_data_at <= config.DATASET_NOW
        assert all(t.minute == 0 and t.second == 0 for t in times)
        assert all(later - earlier >= HOUR for earlier, later in pairwise(times))


def test_values_are_within_the_schema_checks(sample):
    for _, readings in sample.values():
        for r in readings:
            assert -40 <= r.temperature_c <= 60
            assert 0 <= r.humidity_pct <= 100
            assert 0 <= r.co2_ppm <= 10000
            assert 0 <= r.mould_risk_pct <= 100


def test_normal_sensors_send_until_now(plans):
    for p in plans:
        if p.kind == "normal":
            assert p.is_online and p.last_data_at == config.DATASET_NOW


def test_offline_sensors_exist(plans):
    offline = [p for p in plans if p.kind == "offline"]
    assert offline
    assert all(not p.is_online and p.last_data_at < config.DATASET_NOW for p in offline)


def test_online_but_silent_sensors_exist(plans):
    # Deliberate mess from ADR-005: online, but no data for at least 3 days before "now".
    silent = [p for p in plans if p.kind == "online_but_silent"]
    assert silent
    for p in silent:
        assert p.is_online
        assert p.last_data_at <= config.DATASET_NOW - timedelta(days=3)


def test_gaps_are_missing_hours_in_the_readings(sample):
    # Deliberate mess from ADR-005: periods where a sensor sent nothing.
    with_gaps = [(p, r) for p, r in sample.values() if p.gaps]
    assert with_gaps
    for plan, readings in with_gaps:
        times = {r.measured_at for r in readings}
        for first, last in plan.gaps:
            assert first not in times and last not in times
            assert first - HOUR in times  # the gap starts after a real reading


def test_higher_humidity_gives_higher_mould_risk(sample):
    averages = [
        (mean(r.humidity_pct for r in readings), mean(r.mould_risk_pct for r in readings))
        for _, readings in sample.values()
    ]
    dry = [risk for humidity, risk in averages if humidity < 50]
    humid = [risk for humidity, risk in averages if humidity > 65]
    assert dry and humid
    assert mean(humid) > mean(dry)
