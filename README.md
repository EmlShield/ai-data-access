# AI-driven data access (working title)

Exam project (Datamatiker, Zealand): an AI layer in the backend that writes read-only SQL itself,
as an alternative to hard-coded API endpoints.

Status: one question goes all the way through: question → the model writes SQL → SQL check → the
mock database (read-only) → answer, with a full run log. An evaluation runner asks a whole question
set round by round, and a scoring script checks the data each run fetched against reference SQL.
The model can reach the database in two ways, so they can be compared: (a) the AI layer's own tool, and
(b) a small MCP server.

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
| `results/` | Evaluation results, if you use the folder from the README's example (git-ignored) |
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

Only the question, the prompt (rules, the mock schema and the context file), the query results and the
sections found in your own context files (if you use any, see below) are sent, to OpenRouter and Groq or to
Groq alone.

## Ask a question

From `ai-layer/`, with the database running and the mock data loaded:

```sh
npm run ask -- "How many of my sensors look online but have been silent for 3 days or more?" --customer 2
```

`--customer <id>` is required: the customer asking (a simulated login, see "How the AI layer works").
It prints the answer, each SQL attempt, the access method, the tokens used and the path of the run log.
Optional: `--access b` to go through the MCP server (default: `a`), and
`--id <question id> --set <question set id>`, which go into the run log. A missing or invalid customer,
or another access method, prints the usage (exit code 2); a customer that doesn't exist prints `Failed: Unknown customer: <id>`.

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
JSON number from 1: missing or invalid gives 400, a customer that doesn't exist gives 404. `access` is
optional: `"a"` (default) or `"b"`; anything else gives 400. If the database can't be reached, the run
stops with a 500 and no run log is written, so it can't be mistaken for a wrong answer. If the model itself
writes a call that can't be read, the run is logged and comes back with an empty answer and an `error`.

### Search your own context files (optional)

The AI layer can also search a folder of text files with domain knowledge, e.g. research summaries, to
support its judgements and advice. Set `CONTEXT_DIR` to the folder before you start the AI layer or run
`npm run ask`; `context-private/` is git-ignored for this. Without it, everything works, and a search finds nothing.

- macOS / Linux: `export CONTEXT_DIR=/path/to/folder`
- Windows (PowerShell): `$env:CONTEXT_DIR = "C:\path\to\folder"`

All `.md` and `.txt` files are read, also in subfolders. A file has a header and sections. A section
starts with a label: a line of its own in capital letters.

```
title: Mould in homes
year: 2021

TLDR
Mould grows where it stays damp.

KEY FINDINGS
- ...

KEYWORDS
mould, humidity
```

A search returns only the sections TLDR, SCOPE, METHOD, KEY FINDINGS and DEFINITIONS (`SEARCHED_LABELS` in
`settings.ts`), with the file's title and year. KEYWORDS decides between sections that match equally well.

## How the AI layer works

1. **Customer** (`run.ts`): every question carries the customer asking (`customerId`), a simulated
   login: in a real system it would come from the login. The AI layer checks that the customer exists
   before the model is called, and the prompt tells the model to use only that customer's data, except
   when the question compares the customer's buildings with similar buildings. **Limitation:** nothing in
   the database enforces this. The model adds the customer filter itself, so a query without it can
   read other customers' data. A real system needs row-level security in PostgreSQL on top.
2. **Prompt** (`ai-layer/src/prompt.ts`): the rules, the dataset's fixed "now" from `dataset.json`,
   the schema read live from the database, and the data description in `context-sample/`.
   `PROMPT_VERSION` goes up whenever the text changes.
3. **Model loop** (`answer.ts`): the model gets two tools, `run_sql` and `search_context` (point 4). At most
   3 SQL attempts and 2 searches per question. Starting parameters are in `settings.ts`. `run_sql` comes from
   one of two **access methods**:
   - **(a)** the AI layer's own tool.
   - **(b)** a small MCP server (`mcp.ts`), built with the MCP TypeScript SDK. Each question gets its own
     server and client inside the AI layer, connected in memory. No port is opened, so MCP clients outside
     the AI layer can't connect to it.

   Both pass the SQL to the same code (`sql-tool.ts`), which counts the attempts, runs the SQL check and
   the query, and records what happened. So both have the same protection, limits and log.
4. **Context search** (`context.ts`, `search-tool.ts`): keyword search in the files in `CONTEXT_DIR`. A
   section gets one point for each different search word in it, and the best 3 are returned. The model writes
   the search words in the same call as the SQL (`search_words`), and the sections come back under the first rows. In
   tests with the real model, it almost never searched when that was a call of its own. It can use
   `search_context` for one more search.
5. **SQL check** (`check.ts`): PostgreSQL's own parser (`libpg-query`) reads the SQL; the check allows
   exactly one SELECT and walks the whole tree to block writes (also hidden in `WITH`), `SELECT INTO`,
   `FOR UPDATE` and a blocklist of functions (e.g. `set_config`). It notices, without blocking, when
   the model uses the real clock (`NOW()`, `CURRENT_DATE`, ...). A block goes back to the model as a
   message, so it can try again.
6. **Database** (`db.ts`): connects as the read-only user `ai_reader`. Every query runs as
   `BEGIN` → `SET LOCAL statement_timeout = '10s'` → the SQL, unchanged → `ROLLBACK`, and at most
   1,000 rows are read. The model sees at most 50 rows of a result.
7. **Run log** (`runlog.ts`): one JSON file per question with the question and answer, the
   numbers in the answer and whether each is in the context the model got (yes or no), every SQL
   attempt and result, every search and the sections it returned (file, label and SHA-256), every protection event and the layer that caught it, each model call (request
   and response), tokens, times, parameters and IDs, the provider, and, through OpenRouter, the host that
   served each call and its cost. The prompt is stored only as a SHA-256 fingerprint.
   Sections are replaced by a reference, and so are sentences of 40 characters or more that the model copies from
   them; the person asking still gets the answer as it was written. **Limitation:** a sentence the model
   translates, rewords or shortens stays in the log, so read the logs before sharing them.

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

**The prompt is locked** (lock v1, prompt version 12) until the evaluation is done, so all results belong to the same version.
`test/prompt-lock.test.ts` fails if anything the model is sent changes: the prompt, `context-sample/domain-notes.md`, the tool
descriptions, the limits or the model parameters. The model itself isn't locked.

## Development questions and reference SQL

`eval/dev_set/questions.toml` holds 17 test questions (in Danish, like the real users') for tuning
the AI layer, as question set `dev`. Each question names the customer asking and has one or more
reference queries; their results define the correct answer. Its `[[question.accept]]` blocks say
which reference results count as the answer when the fetched data is scored: the query, the answer
columns, and the answer rows (all, the first N, or the rows that match a condition). One question
asks for data the database doesn't have (`expected = "cannot_answer"`): it has no reference
queries, and the correct answer says the data doesn't exist. Where the answer has a row per month,
week or day, the block also names that column (`period`), so the right numbers on the wrong month
don't count. The rules for what counts as a correct answer, and for scoring the fetched data, are at
the top of the file.

`eval/unseen_set/questions.toml` holds the 20 questions the system is evaluated on, as question set
`unseen`, in the same format. They were written by someone else and opened only after the prompt was
locked, so nothing is tuned on them. The reference SQL was written before the model was asked any of
them. 16 are scored on the fetched data; 4 can't be answered (`cannot_answer`) and are checked by hand.

Run all reference queries (from `eval/` with the venv active and the database loaded):

```sh
python -m evaluation.reference
```

It connects as `ai_reader`, so every reference query works with the same rights and time limit as
the model's, and saves the results to `eval/dev_set/reference_results.json`. Another question set can
be given as a path (`python -m evaluation.reference unseen_set/questions.toml`); its results are saved
next to that file.

## Run the evaluation

The evaluation asks the AI layer every question in a set, scores the data each run fetched, and
makes tables. It uses the model, so it needs an API key (step 6) and costs a little: the 17 dev
questions once cost about $0.02 through OpenRouter (measured 2026-12-22).

**1. Start the AI layer** (from `ai-layer/`, as in "Ask a question"): `npm run build`, then `npm start`.

**2. Run the questions** (from `eval/` with the venv active, in a second terminal):

```sh
python -m evaluation.runner --rounds 1 --out ../results/dev-1
```

Each round asks every question once, through `POST /ask`. The results folder (`--out`, any path)
gets `runs.csv` (one line per run) and a copy of each run log in `logs/`. Started again with the same
folder, it skips the runs that went well and retries the failed ones, so a round that has started can
always be finished. Options: `--questions <question file>` (default: the dev set; `unseen_set/questions.toml` is the other), `--pause <seconds>`
between runs, `--url` if the AI layer isn't on `http://localhost:3000`, and `--access b` to ask through
the MCP server (default: `a`). To compare the two, run it once for each with the same `--out`. A run
whose log shows another access method than the one asked for counts as failed.

**3. Score the fetched data:**

```sh
python -m evaluation.scoring --results ../results/dev-1
```

It writes `scores.csv`: one verdict per run, from the data the run's SQL fetched (not the text of
the answer). `correct`: a successful query matches an accepted reference; `wrong`: none does, or the model wrote a
call that can't be read, so there is no answer;
`hand_check`: the script can't decide (more than one way to read the columns fits, the answer is only
found spread over several queries, the month, week or day can't be read, or the right answer is "none"
and the result is empty); `left_out`: the database can't answer the question. For a
hand check, write `correct` or `wrong` in its `hand_verdict` column; scoring again keeps it.

**4. Check the numbers in the answers:**

```sh
python -m evaluation.text_numbers --results ../results/dev-1
```

It writes `numbers.csv`: one verdict per different number (or date) in each answer. `found`: it is in the
rows the run fetched, rounded or, if it has decimals, cut off (36.808 for 36.8088); `skipped`: it isn't data
(from the context the model got, the question, the period or the customer's number); `wrong`: a whole number
for a value that isn't whole, without "ca."; `hand_check`: the script can't find it, so it is calculated or
made up, or it is a whole number after a limit word ("under 2 %" for 1.8), which can be true. Fill in
`hand_verdict` as above. The check only sees that a number is in the data, not that it is on the right
building or in the right order.

**5. Tables:**

```sh
python -m evaluation.report --results ../results/dev-1
```

It writes `results.md` and `results_per_question.csv`, with the access methods kept apart: the share of
correct runs per access method and per question, as two results (script only, where a hand check counts
as not correct, and with the hand verdicts), the numbers in the text the same way (if step 4 was run),
and tokens, time and cost per run (mean, p50, p95).

**6. Review the hand checks** (optional). A checker (we use an AI other than the one being tested) gives
the verdicts a script can't: the open numbers, the questions the database can't answer, a number on the
wrong building, a wrong order, and the judgements and advice in the answers. A person reviews part of them.
The commands run in this order, all with `--results ../results/dev-1` (and `--questions` for another
question set, except `draw`):

| Command | What it does |
|---|---|
| `python -m evaluation.review draw --seed 1` | Before anyone reads the answers: picks 10 % of the runs for a blind check and 10 % others for the review (`draw.json`) |
| *the checker fills in `verdicts.csv`* | The columns and the rules are at the top of `eval/src/evaluation/review.py`. `python -m evaluation.review check --question 05` says if anything is missing for a question |
| `python -m evaluation.review blind` | Stops if a verdict is missing. Writes `blind.csv`: the blind runs without the checker's verdicts |
| *the person fills in `blind.csv`* | |
| `python -m evaluation.review compare` | How much the two disagree, for judgement and advice and for the other checks. Above 20 % the checker isn't trusted there: only the 20 % of the runs that a person checks count for judgement, advice, wrong building and order |
| `python -m evaluation.review review` | Writes `review.csv`: what the person has to review, with the checker's verdicts and notes |
| *the person fills in `review.csv`* | |
| `python -m evaluation.review final` | Writes `final_verdicts.csv` and the results (`review.md`), and copies the number verdicts into `numbers.csv`. Then run step 5 again |

The files a person fills in use semicolons, so a Danish spreadsheet opens them in columns. A verdict is
`correct`, `wrong` or `nothing_to_check`. To add a judgement or advice the checker missed, add a row with an
empty `row` and copy the `run_id`.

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
