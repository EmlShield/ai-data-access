# AI-driven data access (working title)

Exam project (Datamatiker, Zealand): an AI layer in the backend that writes read-only SQL itself,
as an alternative to hard-coded API endpoints.

Status: setup. The repo has the project skeleton and CI; the database and the AI layer itself come next.

Company context files and real data are not part of this repo. Made-up sample files will be
included so the code runs.

## Repo layout

| Folder | What |
|---|---|
| `ai-layer/` | The AI layer: TypeScript service (Hono) |
| `eval/` | The evaluation: Python scripts that test the AI layer from the outside |
| `.github/workflows/ci.yml` | CI: runs on every push |

## Prerequisites

- **Node.js 24** (npm comes with it)
- **Python 3.13** (with pip 25.1 or newer)
- Docker — not needed yet; the database comes in a later step

## Run the tests

**AI layer** (TypeScript):

```sh
cd ai-layer
npm ci
npm run typecheck
npm run lint
npm test
npm run build
```

**Evaluation** (Python):

```sh
cd eval
python -m venv .venv
```

Activate the virtual environment:

- macOS / Linux: `source .venv/bin/activate`
- Windows (PowerShell): `.venv\Scripts\Activate.ps1`

Then:

```sh
python -m pip install --upgrade pip
python -m pip install --group dev
ruff check .
pytest
```

On Windows, if `python` opens the Microsoft Store, use `py` instead to create the venv
(`py -m venv .venv`); after activation, `python` works.

## CI

GitHub Actions runs three jobs in parallel on every push:

1. **AI layer** — typecheck, lint, tests (Vitest), build
2. **Evaluation** — lint (Ruff), tests (pytest)
3. **Secret scan** — gitleaks over the full git history

A local gitleaks pre-commit hook is expected (`gitleaks git --pre-commit --staged`); the CI scan
catches anything committed without it.
