# AI-driven data access (working title)

Exam project (Datamatiker, Zealand): an AI layer in the backend that writes read-only SQL itself,
as an alternative to hard-coded API endpoints.

Status: walking skeleton. One question goes all the way through: question → the model writes SQL →
SQL check → the mock database (read-only) → answer, with a full run log. Access method (b) (an MCP
server) and the evaluation runner come next.

Company context files and real data are not part of this repo. All data in the mock database is
made up, and `context-sample/` holds a made-up context file so the code runs.

## Repo layout

| Folder | What |
|---|---|
| `ai-layer/` | The AI layer: TypeScript service (Hono) |
| `eval/` | Python: the evaluation (tests the AI layer from the outside) and the mock data generator (`mockdata`) |
| `db/init/` | SQL and shell scripts that create the tables and the read-only user when the database starts |
| `dataset.json` | The mock dataset's fixed time window and "now", read by both the generator and the AI layer |
| `context-sample/` | A made-up context file that explains the data to the model |
| `runs/` | Run logs, one JSON file per question (created when you ask; git-ignored) |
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

**5. The AI layer** (from `ai-layer/`):

```sh
cd ai-layer
npm ci
```

**6. An API key: OpenRouter or Groq.** The model is `openai/gpt-oss-20b`, always served by
[Groq](https://console.groq.com). Choose how to reach it with `MODEL_PROVIDER` in `.env`:

- `openrouter` (default, used for the evaluation): through [OpenRouter](https://openrouter.ai), pinned to
  Groq as the only host, with no fallbacks and zero data retention only. Put your key in `.env` as
  `OPENROUTER_API_KEY=...` (it needs credits).
- `groq`: Groq directly. The free tier is enough to try it. Put your key in `.env` as `GROQ_API_KEY=...`.

Only the question, the prompt (rules, the mock schema and the context file) and the query results are
sent, to OpenRouter and Groq or to Groq alone.

## Ask a question

From `ai-layer/`, with the database running and the mock data loaded:

```sh
npm run ask -- "How many of my sensors look online but have been silent for 3 days or more?" --customer 2
```

`--customer <id>` is required: the customer asking (a simulated login, see "How the AI layer works").
It prints the answer, each SQL attempt, the tokens used and the path of the run log. Optional:
`--id <question id> --set <question set id>`, which go into the run log. A missing or invalid customer
prints the usage (exit code 2); a customer that doesn't exist prints `Failed: Unknown customer: <id>`.

Or as an HTTP service (port 3000, or `PORT`):

```sh
npm run build
npm start
```

```sh
curl -X POST http://localhost:3000/ask -H "content-type: application/json" \
  -d '{"question": "How many buildings do I have?", "customerId": 2}'
```

The answer comes back with the run ID; the full run log is written to `runs/`. `customerId` must be a
JSON number from 1: missing or invalid gives 400, a customer that doesn't exist gives 404.

## How the AI layer works

1. **Customer** (`run.ts`): every question carries the customer asking (`customerId`), a simulated
   login: in a real system it would come from the login. The AI layer checks that the customer exists
   before the model is called, and the prompt tells the model to use only that customer's data, except
   when the question compares the customer's buildings with similar buildings. **Limitation:** nothing in
   the database enforces this. The model adds the customer filter itself, so a query without it can
   read other customers' data. A real system needs row-level security in PostgreSQL on top.
2. **Prompt** (`ai-layer/src/prompt.ts`): the rules, the dataset's fixed "now" from `dataset.json`,
   the schema read live from the database, and the context files (`context-sample/`, or the folder in
   `CONTEXT_DIR`). `PROMPT_VERSION` goes up whenever the text changes.
3. **Model loop** (`answer.ts`): the model gets one tool, `run_sql`. At most 3 attempts per question.
   Starting parameters are in `settings.ts`.
4. **SQL check** (`check.ts`): PostgreSQL's own parser (`libpg-query`) reads the SQL; the check allows
   exactly one SELECT and walks the whole tree to block writes (also hidden in `WITH`), `SELECT INTO`,
   `FOR UPDATE` and a blocklist of functions (e.g. `set_config`). It notices, without blocking, when
   the model uses the real clock (`NOW()`, `CURRENT_DATE`, ...). A block goes back to the model as a
   message, so it can try again.
5. **Database** (`db.ts`): connects as the read-only user `ai_reader`. Every query runs as
   `BEGIN` → `SET LOCAL statement_timeout = '10s'` → the SQL, unchanged → `ROLLBACK`, and at most
   1,000 rows are read. The model sees at most 50 rows of a result.
6. **Run log** (`runlog.ts`): one JSON file per question with the question and answer, every SQL
   attempt and result, every protection event and the layer that caught it, each model call (request
   and response), tokens, times, parameters and IDs, the provider, and, through OpenRouter, the host that
   served each call and its cost. The prompt is stored only as a SHA-256 fingerprint,
   so context files never end up in a log.

The protection is layered: the SQL check is a filter; the read-only user, `SET LOCAL` and `ROLLBACK`
are the guarantee behind it.

## Run the tests

**Evaluation and mock data** (Python, from `eval/` with the venv active):

```sh
ruff check .
pytest
```

The tests in `tests/test_database.py` and the database part of `tests/test_dev_set.py` check the
loaded database (steps 2 and 4 above). Without a running database they are skipped, and pytest says
so. Set `REQUIRE_DB=1` to make them fail instead (CI does this).

**AI layer** (TypeScript):

```sh
cd ai-layer
npm ci
npm run typecheck
npm run lint
npm test
npm run build
```

The AI layer's tests use a fake model, so they spend no tokens. The tests that need the database
(`npm run test:db`) are skipped without it; `REQUIRE_DB=1` makes them fail instead (CI does this).

## Development questions and reference SQL

`eval/dev_set/questions.toml` holds 17 test questions (in Danish, like the real users') for tuning
the AI layer. Each question names the customer asking and has one or more reference queries; their
results define the correct answer. One question asks for data the database doesn't have
(`expected = "cannot_answer"`): it has no reference queries, and the correct answer says the data
doesn't exist. The rules for what counts as a correct answer are at the top of the file.

Run all reference queries (from `eval/` with the venv active and the database loaded):

```sh
python -m evaluation.reference
```

It connects as `ai_reader`, so every reference query works with the same rights and time limit as
the model's, and saves the results to `eval/dev_set/reference_results.json`.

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
The window is set in `dataset.json`.

**Deliberate mess**, as in real data:

- Some buildings have never been renovated (empty renovation year).
- Some sensors are online but have sent no data for days.
- Some sensors have gaps: periods with no readings.

Mould risk is stored as a value. It is calculated by a made-up formula from humidity over roughly the
last day; it is not a real mould model.

**Users.** `db_owner` owns the tables and loads the data. `ai_reader` is the user the AI layer
connects as: it can only read (`SELECT`), every kind of write is blocked by missing privileges, and
any single query is stopped after 10 seconds.

## CI

GitHub Actions runs four jobs in parallel on every push:

1. **AI layer** — typecheck, lint, tests (Vitest, fake model), build
2. **Evaluation** — lint (Ruff), tests (pytest) without the database
3. **Database** — starts PostgreSQL with `compose.yaml` (as above), loads the mock data, and runs the
   database tests — Python and the AI layer's — with `REQUIRE_DB=1`
4. **Secret scan** — gitleaks over the full git history

A local gitleaks pre-commit hook is expected (`gitleaks git --pre-commit --staged`); the CI scan
catches anything committed without it.
