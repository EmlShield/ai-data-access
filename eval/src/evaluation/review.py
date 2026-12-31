"""The review of the hand checks (ADR-008 Amendments 5 and 8-10): a checker (an AI) gives the
verdicts a script can't, and a person reviews a part of them.

Run with, in this order (see README):
    python -m evaluation.review draw --results <results folder> --seed <number>
    python -m evaluation.review check --results <results folder> --question 05
    python -m evaluation.review blind --results <results folder> [--questions <question file>]
    python -m evaluation.review compare --results <results folder> [--questions <question file>]
    python -m evaluation.review review --results <results folder> [--questions <question file>]
    python -m evaluation.review final --results <results folder> [--questions <question file>]

draw, after the runner and before any answer is read, picks two groups of runs at random and saves
them in draw.json:
    blind    10 % of the runs, judged without seeing the checker's verdicts
    review   10 % of the runs, where the judgement and advice verdicts are reviewed
It reads only runs.csv, which has no answers. The seed is saved, so the draw can be repeated.

check, while the checker works, says what is missing or not valid in verdicts.csv for one question,
and which questions have no verdicts yet. With --without-context, judgement and advice aren't
required, for a try without the context files.

blind, after the checker has filled in verdicts.csv, stops if a verdict is missing or not valid.
Then it writes blind.csv: the statements from the blind runs, without anything that shows what the
checker decided. The reviewer fills in the verdict column, and adds a row with an empty row number
for a judgement or advice the checker missed.

compare puts the two next to each other and saves comparison.json. Disagreement = (different
verdicts + added statements) / all statements in the blind runs. Rows where both say
nothing_to_check aren't statements. For wrong_building and order, correct and nothing_to_check are
the same verdict: no error found. It is calculated for two groups, judgement and advice and the
other checks, so a bad result in one can't hide behind the other. Above 20 % the checker's verdicts
aren't trusted: for judgement, advice, wrong_building and order, only the drawn runs (blind and
review) count then, because the reviewer has checked all of those. The numbers and cannot_answer
are all reviewed anyway.

review writes review.csv, with the checker's verdicts and notes, for the reviewer to fill in like
blind.csv. It has: every number and cannot_answer; everything in the review runs; from the blind
runs only what the two disagreed on; and every wrong_building and order marked wrong, unless only
the drawn runs count.

final puts it together: the reviewer's verdict where there is one, otherwise the checker's (or
none, outside the drawn runs when only they count). It
writes final_verdicts.csv, copies the number verdicts into numbers.csv (for evaluation.report), and
writes the results for each access method to review.md. It can be run again after a correction.

verdicts.csv has one row per verdict (part, checker_verdict correct / wrong / nothing_to_check):
    number          every hand_check in numbers.csv; statement = the number, as written there
    cannot_answer   every run of a question the database can't answer
    wrong_building  one row per run: is a number written for the wrong building (or room, sensor)?
    order           one row per run: is an order or a comparison wrong?
    judgement       one row per statement, or one row with nothing_to_check
    advice          the same
A judgement or advice statement also needs a section: where in the context files its support is, or
"none". Without support it is wrong (ADR-008 Amendment 4).
"""

import argparse
import csv
import hashlib
import io
import json
import random
import sys
from collections import Counter
from datetime import UTC, datetime
from itertools import product
from pathlib import Path

from evaluation.dev_set import DEV_SET_FILE, load_question_set
from evaluation.runner import RUNS_CSV
from evaluation.text_numbers import FIELDS as NUMBER_FIELDS
from evaluation.text_numbers import NUMBERS_CSV

DRAW_FILE = "draw.json"
BLIND_PERCENT = 10
REVIEW_PERCENT = 10
RUN_FIELDS = ("question_id", "access", "round", "run_id")

VERDICTS_CSV = "verdicts.csv"
VERDICT_FIELDS = [*RUN_FIELDS, "part", "statement", "section", "checker_verdict", "note"]
BLIND_CSV = "blind.csv"
# Not the section either: "none" there means wrong.
BLIND_FIELDS = ["row", *RUN_FIELDS, "part", "statement", "verdict"]
COMPARISON_FILE = "comparison.json"
REVIEW_CSV = "review.csv"
REVIEW_FIELDS = ["row", *VERDICT_FIELDS, "blind_verdict", "reviewer_verdict"]
FINAL_CSV = "final_verdicts.csv"
FINAL_FIELDS = [*RUN_FIELDS, "part", "statement", "section", "checker_verdict", "reviewer_verdict",
                "verdict"]
RESULTS_FILE = "review.md"
LIMIT_PERCENT = 20  # for each of the GROUPS
NOTHING = "nothing_to_check"
NO_SECTION = "none"  # written out, so a section the checker forgot isn't read as "no support"
PER_RUN = ("wrong_building", "order")  # one verdict per run
PER_STATEMENT = ("judgement", "advice")  # one verdict per statement
REVIEWED = ("number", "cannot_answer")  # the reviewer looks at every one
PARTS = (*REVIEWED, *PER_RUN, *PER_STATEMENT)
GROUPS = {
    "judgement and advice": PER_STATEMENT,
    "the other checks": (*REVIEWED, *PER_RUN),
}


def _read(path: Path) -> list[dict[str, str]]:
    """The rows of a CSV file, also after a spreadsheet has saved it: with a BOM, in the Windows
    character set or with semicolons."""
    data = path.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252")
    delimiter = ";" if ";" in text.partition("\n")[0] else ","
    return list(csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter))


def _write_for_spreadsheet(path: Path, fields: list[str], rows: list[dict[str, str]]) -> None:
    """A file a person fills in. With a BOM and semicolons, a Danish spreadsheet opens it in
    columns with the right letters. Each row gets a number, from 1, so it can be found again even
    if the spreadsheet changes the text."""
    with path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=fields, delimiter=";", extrasaction="ignore")
        writer.writeheader()
        for number, row in enumerate(rows, start=1):
            if row["part"] == "number":  # on its own, 4.4 would be shown as the date 4 April
                row = {**row, "statement": f"the number {row['statement']}"}
            writer.writerow({**row, "row": number})


def _stop_at(found: list[str], file: str) -> None:
    if found:
        more = f"\n  ... and {len(found) - 20} more" if len(found) > 20 else ""
        raise ValueError(f"{len(found)} problems in {file}:\n  " + "\n  ".join(found[:20]) + more)


def _filled_in(path: Path, fields: list[str], listed: list[dict[str, str]],
               run_ids: set[str]) -> list[dict[str, str]]:
    """The rows of a file a person has filled in; the last field is their verdict. Stops if
    something is missing or not valid. listed: the rows it was written with. run_ids: the runs a
    statement can be added to. The text of a listed statement isn't compared, because a
    spreadsheet may have changed it."""
    rows = _read(path)
    if rows and not set(fields) <= set(rows[0]):
        raise ValueError(f"{path.name} must have the columns {', '.join(fields)}")
    rows = [{field: (row[field] or "").strip() for field in fields} for row in rows]
    rows = [{**row, fields[-1]: row[fields[-1]].lower()} for row in rows if any(row.values())]

    seen = Counter(row["row"] for row in rows if row["row"])
    originals = {str(number): row for number, row in enumerate(listed, start=1)}
    found = [f"row {number} is missing" for number in originals if not seen[number]]
    found += [f"row {number} is there {times} times" for number, times in seen.items() if times > 1]
    statements = {(row["run_id"], row["part"], row["statement"]) for row in listed}
    for line, row in enumerate(rows, start=2):  # line 1 is the header
        name = f"row {row['row']}" if row["row"] else f"the added statement on line {line}"
        part, verdict, statement = row["part"], row[fields[-1]], row["statement"]
        if row["row"]:
            original = originals.get(row["row"])
            if not original or (row["run_id"], part) != (original["run_id"], original["part"]):
                found.append(f"{name}: not the row {path.name} was written with")
                continue
            if verdict not in allowed(part):
                found.append(f"{name}: {part} can't have the verdict {verdict!r}")
            if part in PER_STATEMENT and not statement and verdict != NOTHING:
                found.append(f"{name}: write the {part} you found in statement, or {NOTHING}")
            continue
        if row["run_id"] not in run_ids:
            found.append(f"{name}: a statement can't be added to the run ID {row['run_id']!r}")
        if part not in PER_STATEMENT:
            found.append(f"{name}: only {' and '.join(PER_STATEMENT)} can be added, not {part!r}")
        if not statement or verdict not in ("correct", "wrong"):
            found.append(f"{name}: it needs a statement and the verdict correct or wrong")
        if (row["run_id"], part, statement) in statements:
            found.append(f"{name}: it is already in the list")
        statements.add((row["run_id"], part, statement))
    _stop_at(found, path.name)
    return rows


def allowed(part: str) -> tuple[str, ...]:
    """The verdicts a part can have."""
    always = ("correct", "wrong")
    return always if part in ("number", "cannot_answer") else (*always, NOTHING)


# 1. The draw


def finished_runs(results_dir: Path) -> list[dict[str, str]]:
    """The runs that went well, sorted by question, access and round, so the order in runs.csv
    doesn't matter. Stops if a run is missing: one that comes later could never be drawn."""
    rows = _read(results_dir / RUNS_CSV)
    runs = {(row["question_id"], row["access"], int(row["round"])): row
            for row in rows if not row["error"]}
    # From all rows, also the failed ones: a question that only failed must be seen as missing.
    questions, accesses = ({row[field] for row in rows} for field in ("question_id", "access"))
    rounds = range(1, max((int(row["round"]) for row in rows), default=0) + 1)
    missing = sorted(set(product(questions, accesses, rounds)) - set(runs))
    if not runs or missing:
        raise ValueError(f"the evaluation isn't finished: {len(runs)} runs went well, "
                         f"{len(missing)} are missing {missing[:5]}. Start the runner again first")
    return [{field: runs[key][field] for field in RUN_FIELDS} for key in sorted(runs)]


def share(runs: int, percent: int) -> int:
    """That many percent of the runs, rounded up."""
    return -(-runs * percent // 100)


def draw(results_dir: Path, seed: int) -> dict:
    """Draws the two groups and saves them. Never over an earlier draw: drawing until the list
    looks good would not be random."""
    path = results_dir / DRAW_FILE
    if path.exists():
        raise FileExistsError(f"{path} exists: the runs are already drawn")
    runs = finished_runs(results_dir)
    blind = share(len(runs), BLIND_PERCENT)
    review = share(len(runs), REVIEW_PERCENT)
    drawn = random.Random(seed).sample(runs, blind + review)  # never the same run twice
    result = {
        "seed": seed,
        "drawn_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "runs": len(runs),
        "blind": drawn[:blind],
        "review": drawn[blind:],
    }
    path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


# 2. The checker's verdicts


def problems(rows: list[dict[str, str]], runs: list[dict[str, str]],
             open_numbers: set[tuple[str, str]], cannot_answer: set[str],
             per_statement: tuple[str, ...] = PER_STATEMENT) -> list[str]:
    """Everything that is missing or not valid in verdicts.csv. open_numbers: (run ID, number) of
    the hand checks in numbers.csv. cannot_answer: the questions the database can't answer.
    per_statement: the parts that need at least one row in every run."""
    found = []
    by_id = {run["run_id"]: run for run in runs}
    for line, row in enumerate(rows, start=2):  # line 1 is the header
        part, verdict, statement = row["part"], row["checker_verdict"], row["statement"]
        if {field: row[field] for field in RUN_FIELDS} != by_id.get(row["run_id"]):
            found.append(f"line {line}: this run isn't in {RUNS_CSV}")
        if part not in PARTS:
            found.append(f"line {line}: the part {part!r} doesn't exist")
            continue
        if verdict not in allowed(part):
            found.append(f"line {line}: {part} can't have the verdict {verdict!r}")
        if part in ("cannot_answer", *PER_RUN) and statement:
            found.append(f"line {line}: {part} must have an empty statement, because the text "
                         "would show the verdict in the blind check. Write it in note")
        if part in PER_STATEMENT and bool(statement) == (verdict == NOTHING):
            found.append(f"line {line}: {part} needs a statement, or {NOTHING} without one")
        if part in PER_STATEMENT and statement:
            section = row["section"].strip().lower()
            if not section:
                found.append(f"line {line}: {part} needs a section, or {NO_SECTION!r} if no "
                             "section supports it")
            if section == NO_SECTION and verdict != "wrong":
                found.append(f"line {line}: {part} without a supporting section must be wrong")

    count = Counter((row["run_id"], row["part"]) for row in rows)
    for run in runs:
        name = f"question {run['question_id']}, access {run['access']}, round {run['round']}"
        expected = [*PER_RUN, *(["cannot_answer"] if run["question_id"] in cannot_answer else [])]
        for part in expected:
            if (number := count[run["run_id"], part]) != 1:
                found.append(f"{name}: {number} rows for {part}, there must be 1")
        for part in per_statement:
            if not count[run["run_id"], part]:
                found.append(f"{name}: no row for {part}")
            elif count[run["run_id"], part] > 1 and any(
                    row["checker_verdict"] == NOTHING for row in rows
                    if (row["run_id"], row["part"]) == (run["run_id"], part)):
                found.append(f"{name}: both {NOTHING} and statements for {part}")
        if "cannot_answer" not in expected and count[run["run_id"], "cannot_answer"]:
            found.append(f"{name}: cannot_answer, but the database can answer the question")

    checked = {(row["run_id"], row["statement"]) for row in rows if row["part"] == "number"}
    for text, numbers in ((f"is open in {NUMBERS_CSV} but has no verdict", open_numbers - checked),
                          (f"has a verdict but isn't open in {NUMBERS_CSV}",
                           checked - open_numbers)):
        found += [f"run {run_id}: the number {number!r} {text}"
                  for run_id, number in sorted(numbers)]
    repeated = Counter((row["run_id"], row["part"], row["statement"]) for row in rows
                       if row["part"] not in PER_RUN)
    found += [f"run {run_id}: the same {part} twice: {statement!r}"
              for (run_id, part, statement), number in repeated.items() if number > 1]
    return found


def read_verdicts(results_dir: Path, question_file: Path, question: str | None = None,
                  per_statement: tuple[str, ...] = PER_STATEMENT) -> list[dict[str, str]]:
    """verdicts.csv, only if it is complete, or only the rows of one question."""
    rows = _read(results_dir / VERDICTS_CSV)
    if rows and list(rows[0]) != VERDICT_FIELDS:
        raise ValueError(f"the columns in {VERDICTS_CSV} must be {', '.join(VERDICT_FIELDS)}")
    runs = finished_runs(results_dir)
    questions = {q.id: q for q in load_question_set(question_file).questions}
    if unknown := {run["question_id"] for run in runs} - set(questions):
        raise ValueError(f"questions {sorted(unknown)} aren't in {question_file}")
    open_numbers = {(row["run_id"], row["number"]) for row in _read(results_dir / NUMBERS_CSV)
                    if row["verdict"] == "hand_check"}
    cannot_answer = {q.id for q in questions.values() if q.cannot_answer}
    if question:
        runs = [run for run in runs if run["question_id"] == question]
        if not runs:
            raise ValueError(f"there are no runs of question {question}")
        run_ids = {run["run_id"] for run in runs}
        rows = [row for row in rows if row["question_id"] == question or row["run_id"] in run_ids]
        open_numbers = {(run_id, number) for run_id, number in open_numbers if run_id in run_ids}
    _stop_at(problems(rows, runs, open_numbers, cannot_answer, per_statement), VERDICTS_CSV)
    return rows


def check_question(results_dir: Path, question: str, question_file: Path = DEV_SET_FILE,
                   without_context: bool = False) -> str:
    """Stops if a verdict for the question is missing or not valid. Otherwise says what is there,
    and which questions have no verdicts yet."""
    rows = read_verdicts(results_dir, question_file, question,
                         () if without_context else PER_STATEMENT)
    parts = Counter(row["part"] for row in rows)
    started = {row["question_id"] for row in _read(results_dir / VERDICTS_CSV)}
    left = sorted({run["question_id"] for run in finished_runs(results_dir)} - started)
    return (f"Question {question} is complete: "
            + ", ".join(f"{parts[part]} {part}" for part in PARTS if parts[part])
            + f". Without verdicts: {', '.join(left) or 'none'}")


# 3. The blind check


def _drawn(results_dir: Path, group: str) -> set[str]:
    """The run IDs of the blind or the review runs."""
    drawn = json.loads((results_dir / DRAW_FILE).read_text(encoding="utf-8"))
    return {run["run_id"] for run in drawn[group]}


def _place(row: dict[str, str]) -> tuple:
    """Sorts verdicts by run and part."""
    return row["question_id"], row["access"], int(row["round"]), PARTS.index(row["part"])


def blind_verdicts(results_dir: Path, question_file: Path) -> list[dict[str, str]]:
    """The checker's verdicts in the blind runs, always in the same order."""
    drawn = _drawn(results_dir, "blind")
    return sorted((row for row in read_verdicts(results_dir, question_file)
                   if row["run_id"] in drawn), key=_place)


def write_blind(results_dir: Path, question_file: Path = DEV_SET_FILE) -> list[dict[str, str]]:
    """The statements from the blind runs, without what the checker decided (only BLIND_FIELDS).
    Never over an earlier file: the reviewer's verdicts would be lost."""
    path = results_dir / BLIND_CSV
    if path.exists():
        raise FileExistsError(f"{path} exists and may have your verdicts in it")
    rows = blind_verdicts(results_dir, question_file)
    _write_for_spreadsheet(path, BLIND_FIELDS, rows)
    return rows


# 4. The comparison


def _fingerprint(results_dir: Path) -> str:
    """Changes if anything in verdicts.csv changes."""
    return hashlib.sha256((results_dir / VERDICTS_CSV).read_bytes()).hexdigest()


def _same(part: str, one: str, other: str) -> bool:
    """Do the two verdicts agree? For a whole run, correct and nothing_to_check both say that no
    error was found."""
    return one == other or (part in PER_RUN and "wrong" not in (one, other))


def _disagreement(pairs: list[dict[str, str]]) -> dict:
    """How much the two disagree; no percentage without statements."""
    added = sum(pair["checker_verdict"] == "" for pair in pairs)
    different = sum(not _same(pair["part"], pair["checker_verdict"], pair["reviewer_verdict"])
                    for pair in pairs) - added
    return {"statements": len(pairs), "different": different, "added": added,
            "percent": round(100 * (different + added) / len(pairs), 1) if pairs else None,
            # Not from the rounded percentage: 20.04 % is above the limit.
            "above_limit": 100 * (different + added) > LIMIT_PERCENT * len(pairs)}


def compare(results_dir: Path, question_file: Path = DEV_SET_FILE) -> dict:
    """The disagreement in the blind runs. Saved once: verdicts changed after the reviewer has
    seen the result would not be blind."""
    path = results_dir / COMPARISON_FILE
    if path.exists():
        raise FileExistsError(f"{path} exists: the blind check is already compared")
    checker = blind_verdicts(results_dir, question_file)
    rows = _filled_in(results_dir / BLIND_CSV, BLIND_FIELDS, checker,
                      {row["run_id"] for row in checker})

    runs = {row["run_id"]: {field: row[field] for field in RUN_FIELDS} for row in checker}
    pairs = []
    for row in rows:
        original = checker[int(row["row"]) - 1] if row["row"] else {}
        pairs.append({
            **runs[row["run_id"]], "part": row["part"],
            "statement": original.get("statement") or row["statement"],
            "checker_verdict": original.get("checker_verdict", ""),  # empty: an added statement
            "reviewer_verdict": row["verdict"]})
    pairs = [pair for pair in pairs
             if (pair["checker_verdict"], pair["reviewer_verdict"]) != (NOTHING, NOTHING)]

    def of(parts: tuple[str, ...]) -> dict:
        return _disagreement([pair for pair in pairs if pair["part"] in parts])

    result = {
        "compared_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "verdicts_sha256": _fingerprint(results_dir),
        "limit_percent": LIMIT_PERCENT,
        "groups": {name: of(parts) for name, parts in GROUPS.items()},
        # Only to see where a group's disagreement comes from; the limit isn't for a single part.
        "parts": {part: {key: value for key, value in of((part,)).items() if key != "above_limit"}
                  for part in PARTS},
        "disagreements": [pair for pair in pairs if not _same(
            pair["part"], pair["checker_verdict"], pair["reviewer_verdict"])],
    }
    path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return result


def comparison_text(result: dict) -> str:
    """What the reviewer sees in the terminal."""
    lines = []
    for group, parts in GROUPS.items():
        for name, row in ((group, result["groups"][group]),
                          *((f"  {part}", result["parts"][part]) for part in parts)):
            percent = "-" if row["percent"] is None else f"{row['percent']} %"
            lines.append(f"{name:20} {percent:>7}   {row['different']} different + "
                         f"{row['added']} added of {row['statements']}")
    for pair in result["disagreements"]:
        lines.append(f"question {pair['question_id']}, access {pair['access']}, round "
                     f"{pair['round']}, {pair['part']}: checker "
                     f"{pair['checker_verdict'] or 'missed it'}, you {pair['reviewer_verdict']}"
                     + (f" ({pair['statement']})" if pair["statement"] else ""))
    limit = result["limit_percent"]
    for group, row in result["groups"].items():
        if row["percent"] is None:
            conclusion = "nothing in the blind runs, so the blind check says nothing about it"
        elif row["above_limit"]:
            conclusion = (f"above {limit} %, so only the drawn runs count for "
                          + " and ".join(p for p in GROUPS[group] if p not in REVIEWED))
        else:
            conclusion = f"not above {limit} %, the checker's verdicts can be used"
        lines.append(f"{group}: {conclusion}")
    return "\n".join(lines)


# 5. The review


def _key(row: dict[str, str]) -> tuple[str, str, str]:
    """Finds one verdict: a statement is only there once in a run and part."""
    return row["run_id"], row["part"], row["statement"]


def _only_drawn(comparison: dict) -> set[str]:
    """The parts where only the drawn runs count: the blind check was above the limit."""
    return {part for name, parts in GROUPS.items()
            if comparison["groups"][name]["above_limit"] for part in parts if part not in REVIEWED}


def review_rows(results_dir: Path, verdicts: list[dict[str, str]]) -> list[dict]:
    """The verdicts the reviewer has to look at, always in the same order. key: the verdict in
    verdicts.csv it is about, or None for a statement the reviewer added in the blind check."""
    comparison = json.loads((results_dir / COMPARISON_FILE).read_text(encoding="utf-8"))
    if comparison["verdicts_sha256"] != _fingerprint(results_dir):
        raise ValueError(f"{VERDICTS_CSV} has changed since the blind check was compared")
    only_drawn = _only_drawn(comparison)
    blind_runs, review_runs = (_drawn(results_dir, group) for group in ("blind", "review"))
    disagreed, rows = {}, []
    for pair in comparison["disagreements"]:
        if not pair["checker_verdict"]:
            rows.append({**pair, "section": "", "note": "", "key": None,
                         "blind_verdict": pair["reviewer_verdict"]})
        elif pair["part"] in PER_STATEMENT and pair["checker_verdict"] == NOTHING:
            disagreed[_key({**pair, "statement": ""})] = pair  # written in the empty row
        else:
            disagreed[_key(pair)] = pair
    for row in verdicts:
        part, pair = row["part"], disagreed.get(_key(row))
        if row["run_id"] in blind_runs:
            needed = pair is not None  # where the two agreed, it is already decided
        else:
            needed = (part in REVIEWED or row["run_id"] in review_runs
                      or (part in PER_RUN and row["checker_verdict"] == "wrong"
                          and part not in only_drawn))
        if needed:
            rows.append({**row, "key": _key(row),
                         "statement": pair["statement"] if pair else row["statement"],
                         "blind_verdict": pair["reviewer_verdict"] if pair else ""})
    return [{**row, "reviewer_verdict": ""} for row in sorted(rows, key=_place)]


def write_review(results_dir: Path, question_file: Path = DEV_SET_FILE) -> list[dict]:
    """Never over an earlier file: the reviewer's verdicts would be lost."""
    path = results_dir / REVIEW_CSV
    if path.exists():
        raise FileExistsError(f"{path} exists and may have your verdicts in it")
    rows = review_rows(results_dir, read_verdicts(results_dir, question_file))
    _write_for_spreadsheet(path, REVIEW_FIELDS, rows)
    return rows


# 6. The final verdicts


def final_verdicts(results_dir: Path, question_file: Path = DEV_SET_FILE) -> list[dict[str, str]]:
    """Every verdict: the reviewer's where there is one, otherwise the checker's. It is empty, so
    it doesn't count, outside the drawn runs for a part where only they count."""
    verdicts = read_verdicts(results_dir, question_file)
    listed = review_rows(results_dir, verdicts)
    runs = {row["run_id"]: {field: row[field] for field in RUN_FIELDS} for row in verdicts}
    filled = _filled_in(results_dir / REVIEW_CSV, REVIEW_FIELDS, listed, set(runs))
    blind_runs = _drawn(results_dir, "blind")
    drawn_runs = blind_runs | _drawn(results_dir, "review")
    only_drawn = _only_drawn(json.loads(
        (results_dir / COMPARISON_FILE).read_text(encoding="utf-8")))

    def counted(row: dict[str, str]) -> str:
        if row["part"] in only_drawn and row["run_id"] not in drawn_runs:
            return ""
        return row["reviewer_verdict"] or row["checker_verdict"]

    reviewed, added = {}, []
    for row in filled:
        original = listed[int(row["row"]) - 1] if row["row"] else {"key": None}
        answer = {"statement": original.get("statement") or row["statement"],
                  "reviewer_verdict": row["reviewer_verdict"]}
        if original["key"]:
            reviewed[original["key"]] = answer
        else:
            added.append({**runs[row["run_id"]], "part": row["part"], "section": "",
                          "checker_verdict": "", **answer})
    rows = []
    for row in verdicts:
        agreed = {"reviewer_verdict": row["checker_verdict"] if row["run_id"] in blind_runs else ""}
        rows.append({**row, **reviewed.get(_key(row), agreed)})
    return [{**row, "verdict": counted(row)}
            for row in sorted([*rows, *added], key=_place)]


def results_text(rows: list[dict[str, str]], comparison: dict) -> str:
    """The results for each access method as a table, and what the review changed."""
    only_drawn = _only_drawn(comparison)
    lines = ["# Results of the hand checks", "",
             "Generated by `python -m evaluation.review final`. The numbers in the text are in "
             "results.md (`python -m evaluation.report`).", "",
             "| | access | checked | correct | wrong | share correct | reviewed by a person "
             "| from |",
             "|---" * 8 + "|"]
    for part in PARTS[1:]:  # not the numbers
        for access in sorted({row["access"] for row in rows}):
            counted = [row for row in rows if (row["part"], row["access"]) == (part, access)
                       and row["verdict"]]
            group = [row for row in counted if row["verdict"] != NOTHING]
            wrong = sum(row["verdict"] == "wrong" for row in group)
            correct = len(group) - wrong
            # The runs marked correct aren't all reviewed, so there can be more errors. In the
            # drawn runs they are.
            at_least = part in PER_RUN and part not in only_drawn
            errors = f"at least {wrong}" if at_least else str(wrong)
            percent = f"{100 * correct / len(group):.1f} %" if group and not at_least else "-"
            runs = len({row["run_id"] for row in counted})
            lines.append(f"| {part} | ({access}) | {len(group)} | {correct} | {errors} | {percent} "
                         f"| {sum(bool(row['reviewer_verdict']) for row in group)} "
                         f"| {runs} {'drawn ' if part in only_drawn else ''}runs |")
    both = [row for row in rows if row["reviewer_verdict"] and row["checker_verdict"]]
    # Also a statement written in the empty row of a run where the checker found nothing.
    added = [row for row in rows if row["part"] in PER_STATEMENT
             and row["verdict"] not in ("", NOTHING) and row["checker_verdict"] in ("", NOTHING)]
    changed = sum(row not in added and not _same(
        row["part"], row["checker_verdict"], row["reviewer_verdict"]) for row in both)
    lines += ["", "wrong_building and order are counted per run, judgement and advice per "
              "statement.", ""]
    if only_drawn:
        *names, last = [part for part in PARTS if part in only_drawn]
        lines += [f"Only the drawn runs count for {', '.join(names)} and {last}, because "
                  f"the blind check was above {comparison['limit_percent']} %. They are a random "
                  "sample of the runs, and a person has checked all of them.", ""]
    lines += [
              f"The reviewer changed {changed} of the {len(both)} verdicts they reviewed, and "
              f"added {len(added)} statements the checker missed.", ""]
    for name, group in comparison["groups"].items():
        percent = "-" if group["percent"] is None else f"{group['percent']} %"
        lines.append(f"- Disagreement in the blind check, {name}: {percent} of "
                     f"{group['statements']}")
    return "\n".join(lines) + "\n"


def write_final(results_dir: Path, question_file: Path = DEV_SET_FILE) -> str:
    rows = final_verdicts(results_dir, question_file)
    comparison = json.loads((results_dir / COMPARISON_FILE).read_text(encoding="utf-8"))
    decided = {_key(row): row["verdict"] for row in rows if row["part"] == "number"}
    numbers = _read(results_dir / NUMBERS_CSV)
    for row in numbers:
        if row["verdict"] == "hand_check":
            row["hand_verdict"] = decided[row["run_id"], "number", row["number"]]
    text = results_text(rows, comparison)
    for file, fields, content in ((NUMBERS_CSV, NUMBER_FIELDS, numbers),
                                  (FINAL_CSV, FINAL_FIELDS, rows)):
        with (results_dir / file).open("w", newline="", encoding="utf-8") as output:
            writer = csv.DictWriter(output, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(content)
    (results_dir / RESULTS_FILE).write_text(text, encoding="utf-8")
    return text


def main() -> None:
    parser = argparse.ArgumentParser(description="The review of the hand checks.")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, text in (("draw", "pick the runs a person checks"),
                       ("check", f"check one question in {VERDICTS_CSV}"),
                       ("blind", f"check {VERDICTS_CSV} and write {BLIND_CSV}"),
                       ("compare", f"compare the filled-in {BLIND_CSV} with {VERDICTS_CSV}"),
                       ("review", f"write {REVIEW_CSV}, the verdicts a person has to review"),
                       ("final", "put the verdicts together and write the results")):
        command = commands.add_parser(name, help=text)
        command.add_argument("--results", type=Path, required=True, help="results folder")
        if name == "draw":
            command.add_argument("--seed", type=int, required=True,
                                 help="any whole number; it is saved")
        else:
            command.add_argument("--questions", type=Path, default=DEV_SET_FILE,
                                 help="question file (default: the dev set)")
        if name == "check":
            command.add_argument("--question", required=True, help="the question's ID, as 05")
            command.add_argument("--without-context", action="store_true",
                                 help="judgement and advice aren't checked yet")
    args = parser.parse_args()
    sys.stdout.reconfigure(errors="replace")  # a letter the terminal doesn't have can't stop it
    folder = args.results.resolve()
    try:
        if args.command == "draw":
            result = draw(folder, args.seed)
            print(f"{result['runs']} runs, seed {result['seed']}: {len(result['blind'])} for the "
                  f"blind check, {len(result['review'])} for the review. Saved {DRAW_FILE}")
        elif args.command == "check":
            print(check_question(folder, args.question, args.questions.resolve(),
                                 args.without_context))
        elif args.command == "blind":
            rows = write_blind(folder, args.questions.resolve())
            print(f"{VERDICTS_CSV} is complete. {len(rows)} rows from "
                  f"{len({row['run_id'] for row in rows})} blind runs. Saved {BLIND_CSV}")
        elif args.command == "review":
            rows = write_review(folder, args.questions.resolve())
            parts = Counter(row["part"] for row in rows)
            print(f"{len(rows)} verdicts to review: "
                  + ", ".join(f"{parts[part]} {part}" for part in PARTS) + f". Saved {REVIEW_CSV}")
        elif args.command == "final":
            print(write_final(folder, args.questions.resolve()))
            print(f"Saved {FINAL_CSV}, {NUMBERS_CSV} and {RESULTS_FILE}")
        else:
            print(comparison_text(compare(folder, args.questions.resolve())))
            print(f"Saved {COMPARISON_FILE}")
    except (ValueError, OSError) as error:
        parser.exit(1, f"Stopped: {error}\n")


if __name__ == "__main__":
    main()
