"""Runs every reference query in a question set and saves the results.

Run with: python -m evaluation.reference [question file]
Without a file it runs the dev set. The results are saved next to the question file, as
reference_results.json, so the unseen set's results stay outside the repo with its questions.

Connects as ai_reader, the AI layer's read-only user, so every reference query is shown to work with
the same rights and the same 10-second limit as the model's own queries.

The results are the correct answers, saved as raw data before anything is compared with them.
Decimal numbers are saved as text, so no decimals are lost: the rounding rule for "a number fits"
needs the full number. Times are not saved (they differ between runs); they are only printed.
"""

import json
import sys
import time
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg

from evaluation.dev_set import DEV_SET_FILE, Question, load_questions
from mockdata import config
from mockdata.load import connection_settings

RESULTS_NAME = "reference_results.json"
RESULTS_FILE = DEV_SET_FILE.with_name(RESULTS_NAME)  # the dev set's results


def results_file(question_file: Path) -> Path:
    return question_file.with_name(RESULTS_NAME)


def to_json_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        # Timestamps with a time zone are written in UTC, whatever the session's time zone is.
        return (value.astimezone(UTC) if value.tzinfo else value).isoformat()
    return value


def run_reference(conn: psycopg.Connection, questions_in: list[Question]) -> dict[str, Any]:
    questions = {}
    for q in questions_in:
        queries = {}
        for name, sql in q.reference.items():
            started = time.perf_counter()
            cur = conn.execute(sql)
            rows = cur.fetchall()
            seconds = time.perf_counter() - started
            print(f"{q.id:>3} {name:<20} {len(rows):>4} rows  {seconds:5.2f} s")
            queries[name] = {
                "columns": [column.name for column in cur.description],
                "rows": [[to_json_value(value) for value in row] for row in rows],
            }
        questions[q.id] = {"customer": q.customer, "question": q.question, "queries": queries}
    return {
        "generator_version": config.GENERATOR_VERSION,
        "dataset_now": config.DATASET_NOW.isoformat(),
        "questions": questions,
    }


def to_text(value: Any, indent: int = 0) -> str:
    """JSON with one table row per line, so the file stays readable and diffs show changed rows."""
    pad = "  " * indent
    # An empty dict (a question with no reference queries) falls through and is written as {}.
    if isinstance(value, dict) and value:
        items = [
            f"{pad}  {json.dumps(key)}: {to_text(item, indent + 1)}" for key, item in value.items()
        ]
        return "{\n" + ",\n".join(items) + f"\n{pad}}}"
    if isinstance(value, list) and value and all(isinstance(row, list) for row in value):
        rows = [f"{pad}  {json.dumps(row, ensure_ascii=False)}" for row in value]
        return "[\n" + ",\n".join(rows) + f"\n{pad}]"
    return json.dumps(value, ensure_ascii=False)


def main() -> None:
    question_file = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else DEV_SET_FILE
    with psycopg.connect(**connection_settings("ai_reader"), autocommit=True) as conn:
        results = run_reference(conn, load_questions(question_file))
    target = results_file(question_file)
    target.write_text(to_text(results) + "\n", encoding="utf-8")
    print(f"Saved {target}")


if __name__ == "__main__":
    main()
