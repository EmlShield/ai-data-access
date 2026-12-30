"""Number check: are the numbers in the answer in the data the run fetched? (ADR-012 Amendment 2-3)

Run with (after the runner, see README):
    python -m evaluation.text_numbers --results <results folder> [--questions <question file>]

It reads runs.csv and the copied run logs in the results folder and writes numbers.csv next to them:
one row per different number (or date) in each answer.

Verdicts, tried in this order:
    found       it is in the rows the model saw, by the number rules in questions.toml.
                A number with decimals may also be cut off: 36.808 for 36.8088
    skipped     it isn't data: from the context files, the question or the period the run searched,
                or the number of the customer asking
    wrong       a whole number for a value that isn't whole, and the text doesn't say "ca."
    hand_check  the script can't find it: calculated, or made up. Or it would be wrong, but comes
                after a limit word ("under 2 %" for 1.8), so the sentence can be true. Fill in
                hand_verdict (correct or wrong) in numbers.csv; running the check again keeps it.

It only sees that a number is there. It can't see a real number on the wrong building, a wrong
order, or a wrong number that happens to be somewhere else in the rows or in the context files.
"""

import argparse
import csv
import json
import math
import re
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal
from pathlib import Path
from typing import Any

from evaluation.dev_set import DEV_SET_FILE, load_question_set
from evaluation.runner import RUNS_CSV
from evaluation.scoring import successful_queries, values_match
from mockdata.config import DATASET_NOW, READINGS_START

NUMBERS_CSV = "numbers.csv"
FIELDS = ["round", "question_set", "question_id", "access", "run_id", "number", "verdict",
          "reason", "in_the_text", "hand_verdict"]
ROWS_SHOWN = 50  # the model sees at most this many rows of a result (MODEL_ROW_CAP in settings.ts)
VERDICTS = ("found", "skipped", "wrong", "hand_check")

# (year, month, day, hour, minute); None = not written
DateParts = tuple[int | None, int | None, int | None, int | None, int | None]


# 1. Reading a text

MONTH = (r"(?P<month>jan(?:uar|uary)?|feb(?:ruar|ruary)?|mar(?:ts|ch|s)?|apr(?:il)?|ma[jyi]"
         r"|jun[ie]?|jul[iy]?|aug(?:ust)?|sep(?:t(?:ember)?)?|o[kc]t(?:ober)?|nov(?:ember)?"
         r"|de[cs](?:ember)?)"
         r"\b\.?")
TIME = (r"(?:[ ,]*(?:kl\.? ?|t ?)?(?P<hour>[0-9]{1,2}):(?P<minute>[0-9]{2})"
        r"(?::[0-9]{2}(?:\.[0-9]+)?)?Z?)")
DATES = [re.compile(pattern, re.IGNORECASE) for pattern in (
    # 2026-11-10T02:00:00.000Z, 2026-11-10, 2026-11
    rf"(?<![0-9])(?P<year>[0-9]{{4}})-(?P<monthno>[0-9]{{2}})"
    rf"(?:-(?P<day>[0-9]{{2}}){TIME}?)?(?![0-9])",
    # 30. november 2026 kl 23:00, 1 September
    rf"(?<![0-9.,])(?P<day>[0-9]{{1,2}})\.? {MONTH}(?:[ -](?P<year>[0-9]{{4}}))?{TIME}?",
    # november 2026
    rf"\b{MONTH}[ -](?P<year>[0-9]{{4}})(?![0-9])",
    # 30.11.2026, and 31.10. when another date follows ("31.10. - 30.11. 2026")
    r"(?<![0-9.,])(?P<day>[0-9]{1,2})\.(?P<monthno>[0-9]{1,2})\."
    r"(?: ?(?P<year>[0-9]{4})(?![0-9])|(?= ?- ?[0-9]{1,2}\.[0-9]{1,2}\.))",
    # 01.10-30.11 2026: without the second dot, only as a range that ends with a year
    r"(?<![0-9.,])(?P<day>[0-9]{2})\.(?P<monthno>[0-9]{2})"
    r"(?: (?P<year>[0-9]{4})(?![0-9])|(?= ?- ?[0-9]{2}\.[0-9]{2} [0-9]{4}(?![0-9])))",
    # 23:00
    rf"(?<![0-9:]){TIME}",
)]
MONTHS = {name: number for number, names in enumerate(
    (("jan",), ("feb",), ("mar",), ("apr",), ("maj", "may", "mai"), ("jun",), ("jul",), ("aug",),
     ("sep",), ("okt", "oct"), ("nov",), ("dec", "des")), start=1) for name in names}

# "1." or "2)" at the start of a line or a table row
LIST_NUMBERING = re.compile(r"^[ \t]*(?:[|>#*-][ \t|*]*)*([0-9]{1,2}[.)])(?=[\s*|]|$)",
                            re.MULTILINE)
# 14 545 (also with the narrow spaces models write), 6,2, 1.000. A digit in a word (CO2) isn't one.
NUMBER = re.compile(r"(?<![0-9.,])[0-9]{1,3}(?: [0-9]{3})+(?![0-9])(?:[.,][0-9]+)*"
                    r"|(?<![^\W_])[0-9]+(?:[.,][0-9]+)*")
APPROXIMATE = re.compile(r"(?:\b(?:ca|cirka|omkring|næsten|omtrent)\b\.?|≈|~)[\s*]*$",
                         re.IGNORECASE)
# "under 2 %": a limit, not a value. Danish, and Norwegian as the model sometimes slips into it.
# Not < and >: the answers contain <br>.
LIMIT = re.compile(r"(?:\b(?:under|over|(?:mere|mindre|flere|færre|højere|lavere) end"
                   r"|(?:mer|mindre|flere|færre|høyere|lavere) enn|mindst|minst|højst|høyst"
                   r"|maks|maksimalt|maksimum|minimum|op til|opp til)\b\.?|[≤≥])[\s*]*$",
                   re.IGNORECASE)
# "kunde 6", "kundenummer (6)", "customer_id = 6": who is asking, not data
CUSTOMER = re.compile(r"\b(?:kunde(?:nummer)?|customer(?:_id)?)[\s*`]*(?:nr\.?|=|:|\()?[\s*`]*$",
                      re.IGNORECASE)

# One character for one, so positions in the text stay the same.
SAME_LENGTH = str.maketrans({"\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-",
                             "\u2014": "-", "\u00a0": " ", "\u2009": " ", "\u202f": " "})
USED = "\x00"  # replaces text that is already read, so it isn't read twice


@dataclass(frozen=True)
class Item:
    text: str  # as written
    start: int
    date: DateParts | None = None
    approximate: bool = False
    limit: bool = False  # after "under", "mindst" and the like
    customer: bool = False  # written as a customer's number


# What the AI layer writes in the log instead of text from the context files. Its digits (a file
# name, a sha256) are not numbers in the answer.
REFERENCE = re.compile(r"<(?:section|quote|prompt) [^<>]*>")


def _date_parts(match: re.Match) -> DateParts | None:
    groups = match.groupdict()
    month = (MONTHS[groups["month"][:3].lower()] if groups.get("month")
             else int(groups["monthno"]) if groups.get("monthno") else None)
    year, day, hour, minute = (int(groups[k]) if groups.get(k) else None
                               for k in ("year", "day", "hour", "minute"))
    if (month is not None and not 1 <= month <= 12) or (day is not None and not 1 <= day <= 31):
        return None
    return year, month, day, hour, minute


def _take(text: str, pattern: re.Pattern, found: list[re.Match]) -> str:
    def use(match: re.Match) -> str:
        found.append(match)
        return USED * len(match.group())
    return pattern.sub(use, text)


def read_text(text: str, names: Iterable[str] = ()) -> tuple[list[Item], list[Item]]:
    """The names (row values with a digit in them, like "8. th") and the dates and numbers written
    in a text. List numbering is left out."""
    text = _take(text.translate(SAME_LENGTH), REFERENCE, [])
    named, items = [], []
    for name in sorted(set(names), key=len, reverse=True):  # the longest first: "18. th", "8. th"
        matches: list[re.Match] = []
        pattern = re.compile(rf"(?<!\w){re.escape(name.translate(SAME_LENGTH))}(?!\w)")
        text = _take(text, pattern, matches)
        named += [Item(name, m.start()) for m in matches]
    for pattern in DATES:
        matches = []
        text = _take(text, pattern, matches)
        items += [Item(m.group().strip(" ,"), m.start(), date=parts)
                  for m in matches if (parts := _date_parts(m))]
    text = _take(text, LIST_NUMBERING, [])
    for m in NUMBER.finditer(text):
        items.append(Item(m.group(), m.start(),
                          approximate=bool(APPROXIMATE.search(text[:m.start()][-20:])),
                          limit=bool(LIMIT.search(text[:m.start()][-20:])),
                          customer=bool(CUSTOMER.search(text[:m.start()][-30:]))))
    return named, sorted(items, key=lambda item: item.start)


def key(number: str) -> str:
    """The same number written the same way: 14 545 = 14545, 6.2 = 6,2."""
    return number.replace(" ", "").replace(".", ",")


def readings(number: str) -> list[str]:
    """Every value a written number can have. "1.000" is 1000 in Danish and 1 in English."""
    parts = re.split(r"[.,]", number.replace(" ", ""))
    if len(parts) == 1:
        return parts
    decimal = f"{''.join(parts[:-1])}.{parts[-1]}"
    if len(parts[0]) <= 3 and all(len(part) == 3 for part in parts[1:]):
        return [decimal, "".join(parts)]
    return [decimal]


# 2. What the run had to go on


@dataclass(frozen=True)
class Known:
    values: list[float | str]  # numbers in the rows the model saw, without a minus sign
    names: list[str]  # texts with a digit in the rows, like "8. th"
    dates: list[DateParts]  # dates in the rows
    given: list[str]  # numbers in the question, as written
    period: list[DateParts]  # dates in the question and the SQL, the dataset's start and "now"
    customer: str  # the customer asking
    context: set[str]  # the answer's numbers that are in the context files (key)


def _number(cell: Any) -> str | None:
    """A cell as a number without its sign ("0,2 lavere" stands for -0.2), or None."""
    if isinstance(cell, bool) or cell is None:
        return None
    text = str(cell).strip()
    try:
        return text.lstrip("+-") if math.isfinite(float(text)) else None
    except ValueError:
        return None


def known(log: dict) -> Known:
    if "answerNumbers" not in log:
        raise ValueError(f"run log version {log.get('logVersion')} doesn't say which numbers are "
                         "in the context files; the number check needs version 5 or newer")
    values, names, dates = [], [], []
    for _, (_, rows) in successful_queries(log):
        for cell in (cell for row in rows[:ROWS_SHOWN] for cell in row.values()):
            if (number := _number(cell)) is not None:
                values.append(number)
            elif isinstance(cell, str) and re.search("[0-9]", cell):
                _, items = read_text(cell)
                if len(items) == 1 and items[0].date and len(items[0].text) == len(cell.strip()):
                    dates.append(items[0].date)
                else:
                    names.append(cell.strip())
    _, question = read_text(log["question"])
    sql = [item for attempt in log["attempts"] for item in read_text(attempt["sql"])[1]]
    window = [(t.year, t.month, t.day, t.hour, t.minute) for t in (READINGS_START, DATASET_NOW)]
    return Known(
        values=list(dict.fromkeys(values)), names=names, dates=dates,
        given=[item.text for item in question if not item.date],
        period=[item.date for item in [*question, *sql] if item.date] + window,
        customer=str(log["ids"]["customerId"]),
        context={key(n["number"]) for n in log["answerNumbers"] if n["inContext"]},
    )


# 3. One number


def _date_in(written: DateParts, dates: list[DateParts]) -> bool:
    """Every part that is written must be the same: "november 2026" is in 2026-11-10 02:00. A date
    without a time in the rows or the SQL is midnight, as in PostgreSQL."""
    exact = [(*date[:3], 0, 0) if date[2] is not None and date[3] is None else date
             for date in dates]
    return any(all(w is None or w == d for w, d in zip(written, date, strict=True))
               for date in exact)


def cut_off_match(written: str, value: str) -> bool:
    """A number with decimals may be cut off instead of rounded: 36.808 for 36.8088. Whole numbers
    may not: 434 for 434.9 stays wrong (ADR-012 Amendment 3)."""
    if "." not in written:
        return False
    last_place = Decimal(1).scaleb(-len(written.split(".")[1]))  # 3 decimals -> 0.001
    return Decimal(value).quantize(last_place, ROUND_DOWN) == Decimal(written)


def judge(item: Item, data: Known) -> tuple[str, str]:
    """(verdict, reason) for one date or number."""
    if item.date:
        if _date_in(item.date, data.dates):
            return "found", "a date in the rows"
        if _date_in(item.date, data.period):
            return "skipped", "a date in the question, the SQL or the dataset's window"
        return "hand_check", "a date that isn't in the rows, the question or the SQL"

    if item.customer and item.text == data.customer:
        return "skipped", "the customer asking"
    written = readings(item.text)
    for value in data.values:
        if any(values_match(w, value) for w in written):
            return "found", f"{value} in the rows"
    for value in data.values:
        if any(cut_off_match(w, value) for w in written):
            return "found", f"{value} in the rows, cut off"
    # A whole number either side of a value that isn't whole: 434 and 435 for 434.9
    whole = [value for value in data.values for w in written if "." not in w
             and int(w) in (math.floor(float(value)), math.ceil(float(value)))]
    if whole and item.approximate:
        return "found", f"approximately {whole[0]} in the rows"
    if key(item.text) in data.context:
        return "skipped", "in the context files"
    if any(values_match(w, g) for w in written for q in data.given for g in readings(q)):
        return "skipped", "in the question"
    if whole and item.limit:  # can be true, but the script can't tell which value it is about
        return "hand_check", f"a limit, close to {whole[0]} in the rows"
    if whole:
        return "wrong", f'a whole number for {whole[0]}, without "ca."'
    return "hand_check", "not in the rows: calculated or made up"


def check_answer(log: dict) -> list[dict[str, str]]:
    """One entry per different number, name or date in the answer, in the order of the text."""
    data = known(log)
    named, items = read_text(log["answer"], data.names)
    entries: dict[Any, tuple[int, str, str, str]] = {}
    for item in named:
        entries.setdefault(item.text, (item.start, item.text, "found", "a name in the rows"))
    for item in items:
        verdict, reason = judge(item, data)
        known_as = item.date or key(item.text)
        earlier = entries.get(known_as)
        # The same number again counts once, with the best verdict ("ca. 435 ... 435").
        if earlier is None or VERDICTS.index(verdict) < VERDICTS.index(earlier[2]):
            entries[known_as] = (earlier[0] if earlier else item.start, item.text, verdict, reason)
    return [{"number": text, "verdict": verdict, "reason": reason,
             "in_the_text": " ".join(log["answer"][max(0, start - 50):start + 50].split())}
            for start, text, verdict, reason in sorted(entries.values())]


# 4. A results folder


def check_results(results_dir: Path, question_file: Path = DEV_SET_FILE) -> list[dict[str, str]]:
    """Checks every run in runs.csv and writes numbers.csv, keeping hand verdicts filled in."""
    question_ids = {q.id for q in load_question_set(question_file).questions}
    path = results_dir / NUMBERS_CSV
    hand = {}
    if path.exists():
        with path.open(newline="", encoding="utf-8") as file:
            hand = {(row["run_id"], row["number"]): row["hand_verdict"]
                    for row in csv.DictReader(file)}

    with (results_dir / RUNS_CSV).open(newline="", encoding="utf-8") as file:
        runs = list(csv.DictReader(file))
    rows = []
    for run in runs:
        if run["error"] or not run["log_file"]:
            continue  # no answer to check; scores.csv counts the failed runs
        if run["question_id"] not in question_ids:
            raise ValueError(f"question {run['question_id']} isn't in {question_file.name}")
        log = json.loads((results_dir / run["log_file"]).read_text(encoding="utf-8"))
        for entry in check_answer(log):
            rows.append({
                **{field: run[field] for field in FIELDS[:5]}, **entry,
                "hand_verdict": hand.get((run["run_id"], entry["number"]), ""),
            })
    with path.open("w", newline="", encoding="utf-8") as file:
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
    rows = check_results(args.results.resolve(), args.questions.resolve())
    print(f"{len(rows)} numbers: " + ", ".join(
        f"{sum(1 for row in rows if row['verdict'] == verdict)} {verdict}" for verdict in VERDICTS))
    print(f"Saved {args.results / NUMBERS_CSV}")


if __name__ == "__main__":
    main()
