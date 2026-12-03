"""Hourly readings and sensor status (ADR-005 and its Amendment 1: the fixed clock).

Two parts:
1. A plan per sensor, made before any reading: does it send until "now", go offline, or stay online
   but go silent? Where are its gaps? This also gives the sensor table's status fields.
2. The readings themselves, hour by hour, produced one at a time (a generator), because ~3 million
   rows would take a lot of memory as one list.

Each sensor and each unit gets its own random generator, made from the seed plus its ID, so a
change for one sensor doesn't shift the values of all the others. Hours inside a gap still draw
their random numbers (the reading is just not kept), so a gap doesn't shift the values after it.

All values are made up. The mould risk formula is invented for this mock data, not a real model.
"""

import math
import random
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta

from mockdata import config
from mockdata.structure import Building, Sensor, Structure

HOUR = timedelta(hours=1)
DAY = timedelta(days=1)

# placement: (base temperature in C, base humidity in %, CO2 in ppm when the room is in use)
PROFILES = {
    "bathroom": (22.5, 55.0, 600),
    "kitchen": (21.5, 50.0, 800),
    "living_room": (21.5, 45.0, 850),
    "bedroom": (20.5, 47.0, 1150),
    "basement": (16.5, 68.0, 500),
    "office": (21.5, 40.0, 950),
    "hallway": (20.5, 42.0, 600),
}
OUTDOOR_CO2_PPM = 420
DAMP_EXTRA_HUMIDITY = 12.0


@dataclass(frozen=True)
class SensorPlan:
    sensor: Sensor
    unit_type: str
    damp: bool
    kind: str  # "normal", "offline" or "online_but_silent"
    is_online: bool
    battery_pct: int
    last_data_at: datetime  # the last hour with a reading
    gaps: tuple[tuple[datetime, datetime], ...]  # (first missing hour, last missing hour)


@dataclass(frozen=True)
class Reading:
    sensor_id: int
    measured_at: datetime
    temperature_c: float
    humidity_pct: float
    co2_ppm: int
    mould_risk_pct: float


def generate_sensor_plans(structure: Structure, seed: int = config.SEED) -> list[SensorPlan]:
    units = {u.unit_id: u for u in structure.units}
    buildings = {b.building_id: b for b in structure.buildings}
    damp_units = {
        u.unit_id
        for u in structure.units
        if _is_damp(random.Random(f"{seed}:unit:{u.unit_id}"), buildings[u.building_id])
    }

    plans = []
    for sensor in structure.sensors:
        rng = random.Random(f"{seed}:sensor:{sensor.sensor_id}")
        kind, is_online, battery_pct, last_data_at = _fate(rng)
        plans.append(
            SensorPlan(
                sensor=sensor,
                unit_type=units[sensor.unit_id].unit_type,
                damp=sensor.unit_id in damp_units,
                kind=kind,
                is_online=is_online,
                battery_pct=battery_pct,
                last_data_at=last_data_at,
                gaps=_gaps(rng, last_data_at),
            )
        )
    return plans


def generate_readings(plan: SensorPlan, seed: int = config.SEED) -> Iterator[Reading]:
    rng = random.Random(f"{seed}:readings:{plan.sensor.sensor_id}")
    base_temp, base_humidity, co2_in_use = PROFILES[plan.sensor.placement]
    smoothed_humidity = None
    shower_after_effect = 0.0

    t = config.READINGS_START
    while t <= plan.last_data_at:
        day_of_year = t.timetuple().tm_yday

        # Temperature: warmest around 1 August, warmest in the afternoon.
        season_temp = math.cos(2 * math.pi * (day_of_year - 213) / 365)
        time_of_day = math.sin(2 * math.pi * (t.hour - 9) / 24)
        temperature = base_temp + 1.5 * season_temp + 0.7 * time_of_day + rng.gauss(0, 0.3)

        # Humidity: highest around mid-September; damp units higher; showers in bathrooms.
        season_humidity = math.cos(2 * math.pi * (day_of_year - 258) / 365)
        shower = shower_after_effect
        shower_after_effect = 0.0
        shower_starts = t.hour in (7, 21) and rng.random() < 0.6
        if plan.sensor.placement == "bathroom" and shower_starts:
            shower, shower_after_effect = 28.0, 12.0
        humidity = (
            base_humidity
            + 6.0 * season_humidity
            + (DAMP_EXTRA_HUMIDITY if plan.damp else 0.0)
            + shower
            + rng.gauss(0, 2.0)
        )
        humidity = min(max(humidity, 15.0), 99.0)

        # CO2: rises when people are in the room.
        in_use = 1.0 if _room_in_use(plan, t) else 0.1
        co2 = OUTDOOR_CO2_PPM + (co2_in_use - OUTDOOR_CO2_PPM) * in_use + rng.gauss(0, 30)
        co2 = min(max(round(co2), 380), 5000)

        # Mould risk (made-up formula): follows humidity averaged over roughly the last day,
        # so one shower doesn't count but days of dampness do. 0 below 65 %, 100 at 90 %.
        if smoothed_humidity is None:
            smoothed_humidity = humidity
        else:
            smoothed_humidity += (humidity - smoothed_humidity) / 24
        mould_risk = min(max((smoothed_humidity - 65.0) * 4.0, 0.0), 100.0)

        if not _in_gap(t, plan.gaps):
            yield Reading(
                sensor_id=plan.sensor.sensor_id,
                measured_at=t,
                temperature_c=round(temperature, 1),
                humidity_pct=round(humidity, 1),
                co2_ppm=co2,
                mould_risk_pct=round(mould_risk, 1),
            )
        t += HOUR


def _is_damp(rng: random.Random, building: Building) -> bool:
    chance = config.SHARE_UNITS_DAMP
    if building.year_built < 1940 and building.renovation_year is None:
        chance *= config.DAMP_FACTOR_OLD_UNRENOVATED
    return rng.random() < chance


def _fate(rng: random.Random) -> tuple[str, bool, int, datetime]:
    """(kind, is_online, battery_pct, last_data_at) for one sensor."""
    now = config.DATASET_NOW
    roll = rng.random()
    if roll < config.SHARE_SENSORS_OFFLINE:
        stopped = now - rng.randint(1, 60) * DAY - rng.randint(0, 23) * HOUR
        return "offline", False, rng.randint(0, 5), stopped
    if roll < config.SHARE_SENSORS_OFFLINE + config.SHARE_SENSORS_ONLINE_BUT_SILENT:
        stopped = now - rng.randint(3, 20) * DAY - rng.randint(0, 23) * HOUR
        return "online_but_silent", True, rng.randint(20, 100), stopped
    battery = rng.randint(5, 19) if rng.random() < 0.1 else rng.randint(20, 100)
    return "normal", True, battery, now


def _gaps(rng: random.Random, last_data_at: datetime) -> tuple[tuple[datetime, datetime], ...]:
    """0-2 periods with no readings. Never in the first or the last day, so the sensor's first and
    last readings stay where the plan says."""
    if rng.random() >= config.SHARE_SENSORS_WITH_GAPS:
        return ()
    gaps = []
    for _ in range(rng.randint(1, 2)):
        length_hours = rng.randint(6, 14 * 24)
        earliest_start = config.READINGS_START + DAY
        latest_start = last_data_at - DAY - length_hours * HOUR
        possible_starts = int((latest_start - earliest_start) / HOUR)
        if possible_starts <= 0:
            continue
        start = earliest_start + rng.randint(0, possible_starts) * HOUR
        gaps.append((start, start + (length_hours - 1) * HOUR))
    return _merge(gaps)


def _merge(gaps: list[tuple[datetime, datetime]]) -> tuple[tuple[datetime, datetime], ...]:
    """Gaps that overlap or touch become one gap."""
    merged: list[tuple[datetime, datetime]] = []
    for first, last in sorted(gaps):
        if merged and first <= merged[-1][1] + HOUR:
            merged[-1] = (merged[-1][0], max(merged[-1][1], last))
        else:
            merged.append((first, last))
    return tuple(merged)


def _in_gap(t: datetime, gaps: tuple[tuple[datetime, datetime], ...]) -> bool:
    return any(first <= t <= last for first, last in gaps)


def _room_in_use(plan: SensorPlan, t: datetime) -> bool:
    if plan.unit_type == "office":
        return t.weekday() < 5 and 8 <= t.hour < 16
    if plan.sensor.placement == "bedroom":
        return t.hour >= 22 or t.hour < 7
    if plan.sensor.placement in ("living_room", "kitchen"):
        return 17 <= t.hour < 22
    return False
