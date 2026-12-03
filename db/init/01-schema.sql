-- Mock database schema (ADR-005): customer -> building -> unit -> sensor -> reading.
-- Own design from the general domain (indoor climate sensors in buildings). All data is made up.
--
-- Runs automatically when the container starts with an empty data volume.
-- Units are part of the column names (temperature_c, humidity_pct, ...) so a reader knows them
-- without extra documentation.

-- Owner of buildings and sensors. The login (later) belongs to the customer.
CREATE TABLE customer (
    customer_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name        text NOT NULL UNIQUE
);

-- Fields chosen so "similar buildings" can be found (ADR-005).
CREATE TABLE building (
    building_id      integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id      integer NOT NULL REFERENCES customer (customer_id),
    building_type    text    NOT NULL
        CHECK (building_type IN ('apartment_building', 'office_building', 'house')),
    area_m2          integer NOT NULL CHECK (area_m2 > 0),
    year_built       integer NOT NULL CHECK (year_built BETWEEN 1800 AND 2026),
    -- NULL = never renovated (deliberate, realistic gap)
    renovation_year  integer CHECK (renovation_year >= year_built),
    number_of_rooms  integer NOT NULL CHECK (number_of_rooms > 0),
    heating_type     text    NOT NULL
        CHECK (heating_type IN ('district_heating', 'natural_gas', 'heat_pump', 'oil', 'electric')),
    postcode         text    NOT NULL CHECK (postcode ~ '^[0-9]{4}$')
);

-- An apartment, an office, or a whole house, depending on the building type.
CREATE TABLE unit (
    unit_id     integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    building_id integer NOT NULL REFERENCES building (building_id),
    unit_type   text    NOT NULL CHECK (unit_type IN ('apartment', 'office', 'house')),
    name        text    NOT NULL,
    UNIQUE (building_id, name)
);

-- is_online and last_data_at are separate on purpose: a sensor can be online but have sent no data
-- for days, which is a different problem from being offline (ADR-005).
CREATE TABLE sensor (
    sensor_id     integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    unit_id       integer NOT NULL REFERENCES unit (unit_id),
    placement     text    NOT NULL
        CHECK (placement IN ('bathroom', 'kitchen', 'living_room', 'bedroom', 'basement', 'office',
                             'hallway')),
    is_online     boolean NOT NULL,
    battery_pct   integer NOT NULL CHECK (battery_pct BETWEEN 0 AND 100),
    -- NULL = the sensor has never sent data
    last_data_at  timestamptz
);

-- One row per sensor per hour. Hours with no row are gaps (dead battery, lost connection, ...).
-- mould_risk_pct is stored, not calculated (ADR-005: the real formula is not known).
CREATE TABLE reading (
    sensor_id      integer      NOT NULL REFERENCES sensor (sensor_id),
    measured_at    timestamptz  NOT NULL,
    temperature_c  numeric(4,1) NOT NULL CHECK (temperature_c BETWEEN -40 AND 60),
    humidity_pct   numeric(4,1) NOT NULL CHECK (humidity_pct BETWEEN 0 AND 100),
    co2_ppm        integer      NOT NULL CHECK (co2_ppm BETWEEN 0 AND 10000),
    mould_risk_pct numeric(4,1) NOT NULL CHECK (mould_risk_pct BETWEEN 0 AND 100),
    PRIMARY KEY (sensor_id, measured_at)
);

-- Indexes on the foreign keys (PostgreSQL doesn't create them by itself) and on time,
-- for questions like "last week in all my buildings".
CREATE INDEX building_customer_id_idx ON building (customer_id);
CREATE INDEX unit_building_id_idx     ON unit (building_id);
CREATE INDEX sensor_unit_id_idx       ON sensor (unit_id);
CREATE INDEX reading_measured_at_idx  ON reading (measured_at);
