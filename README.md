# AI-driven data access (working title)

Exam project (Datamatiker, Zealand): an AI layer in the backend that writes read-only SQL itself,
as an alternative to hard-coded API endpoints.

Status: the mock database and its data generator are in place, with CI. The AI layer itself comes next.

Company context files and real data are not part of this repo. All data in the mock database is
made up; made-up sample context files will be included so the code runs.

## Repo layout

| Folder | What |
|---|---|
| `ai-layer/` | The AI layer: TypeScript service (Hono) |
| `eval/` | Python: the evaluation (tests the AI layer from the outside) and the mock data generator (`mockdata`) |
| `db/init/` | SQL and shell scripts that create the tables and the read-only user when the database starts |
| `compose.yaml` | The mock database (PostgreSQL in Docker) |
| `.github/workflows/ci.yml` | CI: runs on every push |

## Prerequisites

- **Node.js 24** (npm comes with it)
- **Python 3.13** (with pip 25.1 or newer)
- **Docker** (with Docker Compose), for the database

## Getting started

Run the commands from the repo root unless a step says otherwise.

**1. Passwords.** Copy `.env.example` to `.env` and choose your own passwords. `.env` is git-ignored.

**2. Start the database.**

```sh
docker compose up -d --wait
```

The first start creates the tables and the read-only user (`db/init/`). The data stays in a Docker
volume between restarts. `docker compose down` stops the database; `docker compose down -v` also
deletes the data, so the next start begins from scratch.

**3. Python environment.**

```sh
cd eval
python -m venv .venv
```

Activate it:

- macOS / Linux: `source .venv/bin/activate`
- Windows (PowerShell): `.venv\Scripts\Activate.ps1`

Then:

```sh
python -m pip install --upgrade pip
python -m pip install -e . --group dev
```

On Windows, if `python` opens the Microsoft Store, use `py` instead to create the venv
(`py -m venv .venv`); after activation, `python` works.

**4. Load the mock data** (from `eval/`, with the venv active; takes 1–2 minutes):

```sh
python -m mockdata
```

It empties the tables and loads them again in one transaction, so it is safe to run more than once.
The same seed always gives exactly the same data.

## Run the tests

**Evaluation and mock data** (Python, from `eval/` with the venv active):

```sh
ruff check .
pytest
```

The tests in `tests/test_database.py` check the loaded database (steps 2 and 4 above). Without a
running database they are skipped, and pytest says so. Set `REQUIRE_DB=1` to make them fail instead
(CI does this).

**AI layer** (TypeScript):

```sh
cd ai-layer
npm ci
npm run typecheck
npm run lint
npm test
npm run build
```

## The mock database

PostgreSQL 18 with indoor-climate sensor data. The schema is designed from the general domain;
all data is generated (`eval/src/mockdata/`) from a fixed seed.

| Table | What it holds |
|---|---|
| `customer` | The owner of buildings and sensors (20 customers: two large, the rest with 1–2 buildings) |
| `building` | Type (apartment building, office building, house), area in m², year built, year of last renovation (empty = never renovated), number of rooms, heating type, postcode |
| `unit` | An apartment, an office or a whole house, inside a building |
| `sensor` | Where in the unit it hangs (bathroom, kitchen, ...), online or not, battery in %, time of the last data it sent |
| `reading` | One row per sensor per hour: temperature in °C, humidity in %, CO2 in ppm, mould risk in % |

**Time.** Readings run from 2026-06-01 00:00 to 2026-11-30 23:00 UTC. The dataset has a fixed "now":
**2026-11-30 23:00 UTC**. Questions like "in the last 3 days" are measured from that time, not
from the real clock (`NOW()`), so the answers are the same whenever they are asked. All times are UTC.

**Deliberate mess**, as in real data:

- Some buildings have never been renovated (empty renovation year).
- Some sensors are online but have sent no data for days.
- Some sensors have gaps: periods with no readings.

Mould risk is stored as a value. It is calculated by a made-up formula from humidity over roughly the
last day; it is not a real mould model.

**Users.** `db_owner` owns the tables and loads the data. `ai_reader` is the user the AI layer
connects as: it can only read (`SELECT`), and every kind of write is blocked by missing privileges.

## CI

GitHub Actions runs four jobs in parallel on every push:

1. **AI layer** — typecheck, lint, tests (Vitest), build
2. **Evaluation** — lint (Ruff), tests (pytest) without the database
3. **Database** — starts PostgreSQL with `compose.yaml` (as above), loads the mock data, and runs the
   database tests with `REQUIRE_DB=1`
4. **Secret scan** — gitleaks over the full git history

A local gitleaks pre-commit hook is expected (`gitleaks git --pre-commit --staged`); the CI scan
catches anything committed without it.
