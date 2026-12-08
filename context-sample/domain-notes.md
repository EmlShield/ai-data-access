# Domain notes (made-up sample context file)

> A made-up example of a context file, so the project runs without any company's files.
> Real context files go in `context-private/` (git-ignored) and are chosen with `CONTEXT_DIR`.

## What the data is

Indoor climate sensors in buildings. A customer owns buildings; a building has units (an apartment,
an office, or a whole house); a unit has sensors; each sensor sends one reading per hour.

## Words and their meaning

- **Reading:** one row per sensor per hour. A missing hour is a gap (dead battery, lost connection),
  not a zero.
- **Offline sensor:** `sensor.is_online = false`. It has stopped sending.
- **Silent sensor:** `sensor.is_online = true`, but `last_data_at` is 3 days or more before "now".
  It looks online but sends nothing. Treat it as a problem of its own, not as offline.
- **Never renovated:** `building.renovation_year IS NULL`.
- **Mould risk:** `reading.mould_risk_pct`, 0–100 %. Above 70 % counts as high risk in these notes.
- **Indoor climate guide values used in these notes:** temperature 20–24 °C, humidity 40–60 %,
  CO2 below 1,000 ppm.

## How to answer

- Averages over time: average the readings, not the sensors' last values.
- "Per unit" or "per building": join reading → sensor → unit → building.
- When a sensor has gaps, say how many hours are missing instead of filling them in.
