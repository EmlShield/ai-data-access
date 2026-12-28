# Domain notes (made-up sample context file)

> A made-up example of a context file, so the project runs without any company's files.
> Real context files go in `context-private/` (git-ignored) and are chosen with `CONTEXT_DIR`.

## What the data is

Indoor climate sensors in buildings. A customer owns buildings; a building has units (an apartment,
an office, or a whole house); a unit has sensors; each sensor sends one reading per hour.

## Words and their meaning

- **Reading:** one row per sensor per hour. A missing hour is a gap (dead battery, lost connection),
  not a zero.
- **Apartment, office:** a unit (`unit.unit_type`). Its readings come from all its sensors. `sensor.placement` is only the
  room a sensor hangs in, and "office" is also one of those rooms.
- **Offline sensor:** `sensor.is_online = false`. It has stopped sending.
- **Silent sensor:** `sensor.is_online = true`, but `last_data_at` is 3 days or more before "now".
  It looks online but sends nothing. Treat it as a problem of its own, not as offline.
- **Online ("online"):** `sensor.is_online = true` and not silent. A silent sensor doesn't count as online.
- **Not working ("virker ikke"):** offline, silent, or never sent data (`last_data_at IS NULL`).
- **Never renovated:** `building.renovation_year IS NULL`.
- **Mould risk ("skimmelrisiko"):** `reading.mould_risk_pct`, 0–100 %. It means the average of the readings, unless the
  question says otherwise. Above 70 % counts as high risk in these notes.
- **Indoor climate guide values used in these notes:** temperature 20–24 °C, humidity 40–60 %,
  CO2 below 1,000 ppm.
- **Same type and age ("samme type og alder"):** the same `building_type` and the same decade of `year_built` (built in
  1962: 1960–1969). A renovation doesn't change a building's age. Compare each building with two groups, shown
  separately: similar buildings that were never renovated, and similar buildings that were. The building itself isn't in
  either group. A group's average is the average of all its readings, not of the buildings' averages. If a group is
  empty, say so.
- **Kinds of buildings ("slags bygninger"):** group by building type, decade built, and renovated or not, all three
  together.
- **Missing data ("mangler data"):** the share of the expected readings (one per sensor per hour) that are missing, per
  building per calendar month. Above 10 %, that month's numbers for the building can't be trusted.
- **Worst indoor climate ("dårligste indeklima"):** the highest share of readings where any of the three (temperature,
  humidity or CO2) is outside its guide value.
- **How the indoor climate has been ("hvordan har indeklimaet været"):** one row per room: group by
  `sensor.placement`, and don't average the rooms together. For each room, each of the three measurements, compared with
  its guide value.

## Periods

"Now" is the dataset's fixed "now".

- **The last 24 hours ("seneste døgn"):** the 24 hourly readings up to and including "now". The reading exactly 24 hours
  before "now" isn't one of them.
- **The last month ("seneste måned"):** the calendar month that "now" is in, from its first day. Not the last 30 days.
- **The last three months ("sidste tre måneder"):** that calendar month and the two before it.
- **In general ("generelt"):** all the data.
- **Trends:** one value per calendar month, unless the question asks for weeks or days. Weeks run from Monday to Sunday.

## How to answer

- Averages over time: average the readings, not the sensors' last values.
- "Per unit" or "per building": join reading → sensor → unit → building.
- When a sensor has gaps, say how many hours are missing instead of filling them in.
