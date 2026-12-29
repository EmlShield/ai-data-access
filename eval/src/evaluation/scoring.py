"""Data-fetching scoring: did the model's queries fetch the right data? (ADR-010 Amendment 1)

Run with (after the runner, see README):
    python -m evaluation.scoring --results <results folder> [--questions <question file>]

It reads runs.csv and the copied run logs in the results folder, and the reference results next to
the question file, and writes scores.csv next to runs.csv: one verdict per run. This part scores
only the data the queries fetched, not what the answer says (that is the claim check, MAS-33).

Verdicts:
    correct     a successful query matches an accepted reference (or a one-row answer is split
                over several queries)
    wrong       no query fetched the answer, or the model wrote a call that could not be read (then
                there is no answer, ADR-010 Amendment 2)
    hand_check  the script can't decide: more than one column mapping fits, the answer is only found
                spread over several queries, the numbers fit but the month, week or day can't be
                read, or the right answer is "none" and the result is empty. Fill in hand_verdict
                (correct / wrong) in scores.csv; running the scoring again keeps it.
    left_out    the database can't answer the question; it is scored only in the text
    failed      the run itself failed (no run log); start the runner again to retry it
"""

import argparse
import csv
import itertools
import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from evaluation.dev_set import DEV_SET_FILE, Accept, Question, load_question_set
from evaluation.reference import results_file
from evaluation.runner import RUNS_CSV

SCORES_CSV = "scores.csv"
COMPARE_DECIMALS = 6  # a value the model didn't round is compared at 6 decimals (rounding noise)
FIELDS = ["round", "question_set", "question_id", "access", "run_id", "verdict", "reference",
          "attempt", "reason", "hand_verdict"]

Table = tuple[list[str], list[list[Any]]]  # (columns, rows)


# 1. One value


def _decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return Decimal(str(value).strip())
    except InvalidOperation:
        return None


def _decimals_written(text: str) -> int:
    """How many decimals the model's value has, as written (5.50 -> 2, 5 -> 0, 1e-5 -> 5)."""
    exponent = Decimal(text).as_tuple().exponent
    return max(0, -exponent) if isinstance(exponent, int) else 0


def values_match(model: Any, reference: Any) -> bool:
    """ADR-010 and its Amendment 1, for one cell of fetched data against one reference cell."""
    if reference is None:
        return True  # an empty reference cell requires nothing
    if isinstance(reference, bool):
        return str(model).strip().lower() in (("true", "t") if reference else ("false", "f"))
    ref = _decimal(reference)
    if ref is None:  # text: building types, room names
        return model is not None and str(model) == str(reference)
    got = _decimal(model)
    if got is None:
        return False
    if got == ref:
        return True  # exact: counts and IDs, or the full number
    decimals = _decimals_written(str(model).strip())
    if decimals == 0:
        return False  # a whole number for a reference that isn't whole: a different number
    places = Decimal(1).scaleb(-min(decimals, COMPARE_DECIMALS))
    return got.quantize(places, ROUND_HALF_UP) == ref.quantize(places, ROUND_HALF_UP)


def _rows_match(model_row: tuple, reference_row: tuple) -> bool:
    return all(values_match(m, r) for m, r in zip(model_row, reference_row, strict=True))


# 2. One month, week or day (ADR-010 Amendment 4)

MONTHS = ("jan", "feb", "mar", "apr", "maj", "jun", "jul", "aug", "sep", "okt", "nov", "dec")
ENGLISH = {"may": "maj", "oct": "okt"}  # the other months start with the same letters
# A column with one of these in its name says that it holds the period.
PERIOD_NAMES = {
    "month": re.compile(r"month|måned|maaned|mdr", re.IGNORECASE),
    "week": re.compile(r"week|uge", re.IGNORECASE),
    "day": re.compile(r"day|dag|date|dato", re.IGNORECASE),
}
DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})(?:[T ].*)?")
YEAR_NUMBER = re.compile(r"(\d{4})-?W?(\d{1,2})", re.IGNORECASE)  # 2026-09, 2026-W36
MONTH_NAME = re.compile(r"([a-zæøå]{3,9})\.?(?: (\d{4}))?", re.IGNORECASE)
NUMBER = re.compile(r"(?:uge |week )?(\d{1,2})(?:\.0+)?", re.IGNORECASE)

Period = tuple[int | None, int]  # (year, or None when it isn't written; month, ISO week or day)


def read_period(value: Any, kind: str, column: str) -> Period | None:
    """The month, week or day in one cell, however the model wrote it; None if it can't be read.
    A bare number only counts in a column named as the period: 2 can also be two buildings."""
    text = str(value).strip()
    if match := DATE.fullmatch(text):
        try:
            day = date(*(int(part) for part in match.groups()))
        except ValueError:
            return None
        if kind == "month":
            return day.year, day.month
        if kind == "week":
            return day.isocalendar().year, day.isocalendar().week
        return day.year, day.timetuple().tm_yday
    if kind == "day":
        return None  # a day without its month could be any month's
    last = 12 if kind == "month" else 53
    if match := YEAR_NUMBER.fullmatch(text):
        year, number = int(match[1]), int(match[2])
        return (year, number) if 1 <= number <= last else None
    if kind == "month" and (match := MONTH_NAME.fullmatch(text)):
        short = match[1][:3].lower()
        short = ENGLISH.get(short, short)
        return (int(match[2]) if match[2] else None, MONTHS.index(short) + 1) \
            if short in MONTHS else None
    if (match := NUMBER.fullmatch(text)) and PERIOD_NAMES[kind].search(column):
        return (None, int(match[1])) if 1 <= int(match[1]) <= last else None
    return None


def _same_period(model: Period, reference: Period) -> bool:
    return model[1] == reference[1] and model[0] in (None, reference[0])


# 3. One query against one accepted reference


def answer_rows(accept: Accept, reference: Table,
                wanted_columns: tuple[str, ...] | None = None) -> list[tuple]:
    """The answer rows, in the answer columns: all, the first N, or the rows that match."""
    columns, rows = reference
    if accept.first is not None:
        rows = rows[: accept.first]
    elif accept.where:
        index = {c: i for i, c in enumerate(columns)}
        rows = [r for r in rows if all(r[index[c]] == v for c, v in accept.where.items())]
    return _project(reference[0], rows, wanted_columns or accept.columns)


def _project(columns: list[str], rows: list[list[Any]], wanted: tuple[str, ...]) -> list[tuple]:
    index = [columns.index(c) for c in wanted]
    return list(dict.fromkeys(tuple(row[i] for i in index) for row in rows))  # a repeat counts once


def matching_mappings(model: Table, accept: Accept, reference: Table, *,
                      need_all: bool = True) -> list[tuple[str, ...]]:
    """Every way to read the model's columns as the answer columns that passes the two-part rule:
    (1) every row the model fetched is in the reference, (2) every answer row was fetched (not
    required with need_all=False). The period is checked afterwards (check_period)."""
    model_columns, model_rows = model
    all_rows = _project(reference[0], reference[1], accept.columns)
    wanted = answer_rows(accept, reference)

    # A model column can only be answer column k if every value in it is somewhere in column k.
    candidates = []
    for k in range(len(accept.columns)):
        reference_values = [row[k] for row in all_rows]
        candidates.append([
            name for name in model_columns
            if all(any(values_match(row[name], ref) for ref in reference_values)
                   for row in model_rows)
        ])

    found = []
    for mapping in itertools.product(*candidates):
        if len(set(mapping)) < len(mapping):
            continue  # two answer columns can't share one model column
        fetched = list(dict.fromkeys(tuple(row[name] for name in mapping) for row in model_rows))
        part1 = all(any(_rows_match(m, r) for r in all_rows) for m in fetched)
        part2 = not need_all or all(any(_rows_match(m, r) for m in fetched) for r in wanted)
        if part1 and part2:
            found.append(mapping)
    return found


def check_period(model: Table, mapping: tuple[str, ...], accept: Accept, reference: Table) -> str:
    """The numbers fit; do they belong to the right months, weeks or days? The two-part rule again,
    now with the period and the numbers together. "correct", "wrong", or "unreadable" when no column
    can be read as the period."""
    kind = accept.period
    with_period = (kind, *accept.columns)

    def split(rows: list[tuple]) -> list[tuple[Period, tuple]]:
        return [(read_period(row[0], kind, kind), row[1:]) for row in rows]

    all_rows = split(_project(reference[0], reference[1], with_period))
    wanted = split(answer_rows(accept, reference, with_period))

    def fits(m: tuple[Period, tuple], r: tuple[Period, tuple]) -> bool:
        return _same_period(m[0], r[0]) and _rows_match(m[1], r[1])

    columns, rows = model
    verdict = "unreadable"
    for column in columns:
        periods = [read_period(row[column], kind, column) for row in rows]
        if column in mapping or None in periods:
            continue
        fetched = [(period, tuple(row[name] for name in mapping))
                   for period, row in zip(periods, rows, strict=True)]
        if (all(any(fits(m, r) for r in all_rows) for m in fetched)
                and all(any(fits(m, r) for m in fetched) for r in wanted)):
            return "correct"
        if PERIOD_NAMES[kind].search(column):  # another date column isn't proof of a wrong period
            verdict = "wrong"
    return verdict


# 4. One run


@dataclass(frozen=True)
class Score:
    verdict: str
    reason: str
    reference: str = ""  # the accepted reference that matched, e.g. main or month
    attempt: str = ""  # the SQL attempt that matched


def successful_queries(log: dict) -> list[tuple[int, Table]]:
    """(attempt number, (columns, rows as dicts)) for every SQL attempt that returned rows."""
    found = []
    for attempt in log["attempts"]:
        result = attempt.get("result") or {}
        if result.get("ok") and result.get("columns"):
            found.append((attempt["attempt"], (result["columns"], result["rows"])))
    return found


def score_run(question: Question, log: dict, reference: dict[str, Table]) -> Score:
    if question.cannot_answer:
        return Score("left_out", "the database can't answer it; scored only in the text")
    if log.get("modelError"):  # also when an earlier query was right: the user got no answer
        return Score("wrong", "no answer: the model wrote a call that could not be read")
    queries = successful_queries(log)
    if not queries:
        return Score("wrong", "no SQL attempt returned rows")

    unsure = []  # why the script can't decide
    wrong_period = []
    for accept in question.accept:
        for attempt, table in queries:
            where = f"{accept.query}: attempt {attempt}"
            if accept.answer_is_none and _says_none(table):
                unsure.append(f'{where} is empty or 0, and the right answer is "none"')
                continue
            mappings = matching_mappings(table, accept, reference[accept.query])
            if len(mappings) > 1:
                unsure.append(f"{where} fits {len(mappings)} ways (more than one column mapping)")
            elif mappings:
                period = "correct"
                if accept.period:
                    period = check_period(table, mappings[0], accept, reference[accept.query])
                if period == "correct":
                    return Score("correct", f"columns {', '.join(mappings[0])}", accept.query,
                                 str(attempt))
                if period == "wrong":
                    wrong_period.append(f"{where} has the right numbers on the wrong "
                                        f"{accept.period}")
                else:
                    unsure.append(f"{where} has the right numbers, but no {accept.period} the "
                                  "script can read")
            elif accept.answer_is_none and matching_mappings(
                    table, accept, reference[accept.query], need_all=False):
                unsure.append(f'{where} has only some of the rows, and the right answer is "none"')
    if unsure:
        return Score("hand_check", "; ".join(unsure))
    if wrong_period:
        return Score("wrong", "; ".join(wrong_period))

    for accept in question.accept:
        wanted = answer_rows(accept, reference[accept.query])
        if len(wanted) == 1 and _one_row_split(wanted[0], queries):
            return Score("correct", "one-row answer split over several queries", accept.query,
                         "+".join(str(a) for a, _ in queries))
        if _all_values_somewhere(wanted, queries):
            return Score("hand_check", f"{accept.query}: the answer values are only found spread "
                         "over several queries")
    return Score("wrong", "no query matches an accepted reference")


def _says_none(table: Table) -> bool:
    """An empty result, or one row with only zeros (a count)."""
    rows = table[1]
    return not rows or (len(rows) == 1 and all(_decimal(v) == 0 for v in rows[0].values()))


def _one_row_split(wanted: tuple, queries: list[tuple[int, Table]]) -> bool:
    """Each value of a one-row answer is a value of a one-row result (Q1: total and online
    counted in two queries). One-row results only, so a value can't be picked out of a long list
    by chance."""
    single = [rows[0] for _, (_, rows) in queries if len(rows) == 1]
    return all(ref is None or any(values_match(v, ref) for row in single for v in row.values())
               for ref in wanted)


def _all_values_somewhere(wanted: list[tuple], queries: list[tuple[int, Table]]) -> bool:
    values = [v for _, (_, rows) in queries for row in rows for v in row.values()]
    return all(ref is None or any(values_match(v, ref) for v in values)
               for row in wanted for ref in row)


# 5. A results folder


def load_reference(question_file: Path) -> dict[str, dict[str, Table]]:
    saved = json.loads(results_file(question_file).read_text(encoding="utf-8"))
    return {qid: {name: (r["columns"], r["rows"]) for name, r in q["queries"].items()}
            for qid, q in saved["questions"].items()}


def score_results(results_dir: Path, question_file: Path = DEV_SET_FILE) -> list[dict[str, str]]:
    """Scores every run in runs.csv and writes scores.csv, keeping hand verdicts filled in."""
    question_set = load_question_set(question_file)
    questions = {q.id: q for q in question_set.questions}
    reference = load_reference(question_file)
    scores_path = results_dir / SCORES_CSV
    hand = {}
    if scores_path.exists():
        with scores_path.open(newline="", encoding="utf-8") as file:
            hand = {row["run_id"]: row["hand_verdict"] for row in csv.DictReader(file)}

    with (results_dir / RUNS_CSV).open(newline="", encoding="utf-8") as file:
        runs = list(csv.DictReader(file))
    rows = []
    for run in runs:
        if run["error"] or not run["log_file"]:
            score = Score("failed", run["error"] or "no run log")
        else:
            log = json.loads((results_dir / run["log_file"]).read_text(encoding="utf-8"))
            question = questions[run["question_id"]]
            score = score_run(question, log, reference.get(question.id, {}))
        rows.append({
            "round": run["round"], "question_set": run["question_set"],
            "question_id": run["question_id"], "access": run["access"], "run_id": run["run_id"],
            "verdict": score.verdict, "reference": score.reference, "attempt": score.attempt,
            "reason": score.reason, "hand_verdict": hand.get(run["run_id"], ""),
        })
    with scores_path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--results", type=Path, required=True,
                        help="results folder from the runner (runs.csv + logs/)")
    parser.add_argument("--questions", type=Path, default=DEV_SET_FILE,
                        help="question file (default: the dev set)")
    args = parser.parse_args()
    rows = score_results(args.results.resolve(), args.questions.resolve())
    counts = {}
    for row in rows:
        counts[row["verdict"]] = counts.get(row["verdict"], 0) + 1
    print(", ".join(f"{n} {verdict}" for verdict, n in sorted(counts.items())))
    print(f"Saved {args.results / SCORES_CSV}")


if __name__ == "__main__":
    main()
