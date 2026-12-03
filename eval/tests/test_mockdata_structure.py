import re

import pytest

from mockdata import config
from mockdata.structure import (
    BUILDING_TYPES,
    HEATING_TYPES,
    Structure,
    generate_structure,
)

PLACEMENTS = {"bathroom", "kitchen", "living_room", "bedroom", "basement", "office", "hallway"}


@pytest.fixture(scope="module")
def structure() -> Structure:
    return generate_structure()


def test_same_seed_gives_identical_data(structure):
    assert generate_structure() == structure


def test_different_seed_gives_different_data(structure):
    assert generate_structure(seed=1) != structure


def test_customers_have_a_skewed_spread(structure):
    counts = [
        sum(b.customer_id == c.customer_id for b in structure.buildings)
        for c in structure.customers
    ]
    assert len(structure.customers) == len(config.LARGE_CUSTOMER_BUILDINGS) + config.SMALL_CUSTOMERS
    assert sorted(c for c in counts if c >= 10) == sorted(config.LARGE_CUSTOMER_BUILDINGS)
    assert all(c in (1, 2) for c in counts if c < 10)


def test_ids_count_up_from_one(structure):
    for rows, id_field in [
        (structure.customers, "customer_id"),
        (structure.buildings, "building_id"),
        (structure.units, "unit_id"),
        (structure.sensors, "sensor_id"),
    ]:
        assert [getattr(row, id_field) for row in rows] == list(range(1, len(rows) + 1))


def test_every_reference_points_to_an_existing_row(structure):
    customer_ids = {c.customer_id for c in structure.customers}
    building_ids = {b.building_id for b in structure.buildings}
    unit_ids = {u.unit_id for u in structure.units}
    assert all(b.customer_id in customer_ids for b in structure.buildings)
    assert all(u.building_id in building_ids for u in structure.units)
    assert all(s.unit_id in unit_ids for s in structure.sensors)


def test_values_match_the_schema_checks(structure):
    for b in structure.buildings:
        assert b.building_type in BUILDING_TYPES
        assert b.heating_type in HEATING_TYPES
        assert re.fullmatch(r"[0-9]{4}", b.postcode)
        assert b.area_m2 > 0 and b.number_of_rooms > 0
        assert b.renovation_year is None or b.year_built <= b.renovation_year <= 2025
    for s in structure.sensors:
        assert s.placement in PLACEMENTS


def test_some_buildings_were_never_renovated(structure):
    # Deliberate mess from ADR-005: an empty renovation year.
    assert any(b.renovation_year is None for b in structure.buildings)
    assert any(b.renovation_year is not None for b in structure.buildings)


def test_sensors_per_unit_follow_adr_005(structure):
    sensors_per_unit = {u.unit_id: 0 for u in structure.units}
    for s in structure.sensors:
        sensors_per_unit[s.unit_id] += 1
    allowed = {"apartment": range(1, 4), "house": range(1, 6), "office": range(1, 4)}
    for u in structure.units:
        assert sensors_per_unit[u.unit_id] in allowed[u.unit_type]


def test_unit_types_fit_the_building_type(structure):
    expected = {"apartment_building": "apartment", "office_building": "office", "house": "house"}
    building_types = {b.building_id: b.building_type for b in structure.buildings}
    for u in structure.units:
        assert u.unit_type == expected[building_types[u.building_id]]
