"""Customers, buildings, units and sensors: everything in the mock database except the readings.

Pure Python, no database. One random generator, created from the seed, is used in a fixed order,
so the same seed always gives exactly the same objects. IDs are set here (1, 2, 3, ...) so the
readings can refer to the sensors.

The allowed values below must match the CHECK constraints in db/init/01-schema.sql.
"""

import random
from dataclasses import dataclass

from mockdata import config

BUILDING_TYPES = ("apartment_building", "office_building", "house")
# Large customers are like housing companies (mostly apartment buildings);
# small customers are mostly private owners (mostly houses).
BUILDING_TYPE_WEIGHTS_LARGE = (0.85, 0.15, 0.0)
BUILDING_TYPE_WEIGHTS_SMALL = (0.25, 0.15, 0.60)

HEATING_TYPES = ("district_heating", "natural_gas", "heat_pump", "oil", "electric")
HEATING_TYPE_WEIGHTS = (0.65, 0.15, 0.10, 0.05, 0.05)  # assumption: rough Danish spread

# (first year, last year, weight): more old buildings than new ones
BUILDING_ERAS = ((1880, 1939, 0.30), (1940, 1979, 0.40), (1980, 2024, 0.30))

# Homes always get a bathroom sensor first (mould risk is highest there), offices an office sensor.
HOME_PLACEMENTS = ("bedroom", "living_room", "kitchen")
HOUSE_EXTRA_PLACEMENTS = ("basement",)
OFFICE_PLACEMENTS = ("kitchen", "hallway")


@dataclass(frozen=True)
class Customer:
    customer_id: int
    name: str


@dataclass(frozen=True)
class Building:
    building_id: int
    customer_id: int
    building_type: str
    area_m2: int
    year_built: int
    renovation_year: int | None  # None = never renovated
    number_of_rooms: int
    heating_type: str
    postcode: str


@dataclass(frozen=True)
class Unit:
    unit_id: int
    building_id: int
    unit_type: str
    name: str


@dataclass(frozen=True)
class Sensor:
    sensor_id: int
    unit_id: int
    placement: str


@dataclass(frozen=True)
class Structure:
    customers: list[Customer]
    buildings: list[Building]
    units: list[Unit]
    sensors: list[Sensor]


def generate_structure(seed: int = config.SEED) -> Structure:
    rng = random.Random(seed)
    customers: list[Customer] = []
    buildings: list[Building] = []
    units: list[Unit] = []
    sensors: list[Sensor] = []

    building_counts = list(config.LARGE_CUSTOMER_BUILDINGS) + [
        2 if rng.random() < config.SMALL_CUSTOMER_SHARE_WITH_TWO_BUILDINGS else 1
        for _ in range(config.SMALL_CUSTOMERS)
    ]
    rng.shuffle(building_counts)  # so the large customers don't always get the first IDs

    for customer_id, building_count in enumerate(building_counts, start=1):
        customers.append(Customer(customer_id, f"Customer {customer_id:02d}"))
        is_large = building_count >= 10
        many_sensors = rng.random() < config.SHARE_OF_CUSTOMERS_WITH_MANY_SENSORS
        postcodes = rng.sample(config.POSTCODES, k=3 if is_large else 1)

        for _ in range(building_count):
            building, unit_specs = _building(
                rng, len(buildings) + 1, customer_id, is_large, postcodes
            )
            buildings.append(building)
            for unit_type, unit_name in unit_specs:
                unit = Unit(len(units) + 1, building.building_id, unit_type, unit_name)
                units.append(unit)
                for placement in _placements(rng, unit_type, many_sensors):
                    sensors.append(Sensor(len(sensors) + 1, unit.unit_id, placement))

    return Structure(customers, buildings, units, sensors)


def _building(
    rng: random.Random, building_id: int, customer_id: int, is_large: bool, postcodes: list[str]
) -> tuple[Building, list[tuple[str, str]]]:
    """One building, plus the (unit_type, name) of each unit in it."""
    weights = BUILDING_TYPE_WEIGHTS_LARGE if is_large else BUILDING_TYPE_WEIGHTS_SMALL
    building_type = rng.choices(BUILDING_TYPES, weights=weights)[0]

    if building_type == "apartment_building":
        count = rng.randint(6, 18)
        unit_specs = [("apartment", name) for name in _apartment_names(count)]
        area_m2 = count * rng.randint(60, 110)
        number_of_rooms = sum(rng.randint(2, 4) for _ in range(count))
    elif building_type == "office_building":
        count = rng.randint(2, 6)
        unit_specs = [("office", f"Office {i}") for i in range(1, count + 1)]
        area_m2 = count * rng.randint(150, 400)
        number_of_rooms = sum(rng.randint(3, 10) for _ in range(count))
    else:
        unit_specs = [("house", "House")]
        area_m2 = rng.randint(90, 240)
        number_of_rooms = rng.randint(3, 7)

    year_built = _year_built(rng)
    building = Building(
        building_id=building_id,
        customer_id=customer_id,
        building_type=building_type,
        area_m2=area_m2,
        year_built=year_built,
        renovation_year=_renovation_year(rng, year_built),
        number_of_rooms=number_of_rooms,
        heating_type=rng.choices(HEATING_TYPES, weights=HEATING_TYPE_WEIGHTS)[0],
        postcode=rng.choice(postcodes),
    )
    return building, unit_specs


def _apartment_names(count: int) -> list[str]:
    """Danish style: two apartments per floor, "st. tv", "st. th", "1. tv", "1. th", ..."""
    names = []
    for i in range(count):
        floor = "st." if i // 2 == 0 else f"{i // 2}."
        side = "tv" if i % 2 == 0 else "th"
        names.append(f"{floor} {side}")
    return names


def _year_built(rng: random.Random) -> int:
    first, last, _ = rng.choices(BUILDING_ERAS, weights=[era[2] for era in BUILDING_ERAS])[0]
    return rng.randint(first, last)


def _renovation_year(rng: random.Random, year_built: int) -> int | None:
    """None (never renovated) for new buildings and for about half of the others."""
    if year_built > 2010 or rng.random() < 0.5:
        return None
    return rng.randint(max(year_built + 15, 1960), 2025)


def _placements(rng: random.Random, unit_type: str, many_sensors: bool) -> list[str]:
    """Where each sensor in a unit hangs. ADR-005: apartment 1-3 sensors, house 1-5."""
    if unit_type == "apartment":
        low, high = (2, 3) if many_sensors else (1, 2)
        first, others = "bathroom", HOME_PLACEMENTS
    elif unit_type == "house":
        low, high = (3, 5) if many_sensors else (1, 3)
        first, others = "bathroom", HOME_PLACEMENTS + HOUSE_EXTRA_PLACEMENTS
    else:  # office: not set in ADR-005, chosen as 1-3
        low, high = 1, 3
        first, others = "office", OFFICE_PLACEMENTS
    count = rng.randint(low, high)
    return [first, *rng.sample(others, k=count - 1)]
