"""Data-fetching scoring (ADR-010 Amendment 1), with small made-up tables like the dev set's."""

import csv
import json

import pytest

from evaluation.dev_set import Accept, Question
from evaluation.scoring import (
    matching_mappings,
    read_period,
    score_results,
    score_run,
    values_match,
)

# 1. One value


@pytest.mark.parametrize(("model", "reference", "expected"), [
    # ADR-010's example: reference 5.5137
    ("5.5137", "5.5137", True),
    ("5.51", "5.5137", True),  # rounded to the decimals the model used
    ("5.5", "5.5137", True),
    ("5.52", "5.5137", False),  # close, but a different number
    ("6", "5.5137", False),  # a whole number is wrong (no "omkring" in SQL)
    ("5.50", "5.5137", False),  # two decimals: 5.51 was needed
    # rounding noise: unrounded values are compared at 6 decimals
    (1.5437000000000002, "1.5437000000000000", True),
    ("1.5437010000000000", "1.5437000000000000", False),
    # counts and IDs exact, also when the database sends them as text
    ("335", 335, True),
    (335, 335, True),
    ("334", 335, False),
    ("0", "0E-20", True),  # the reference is whole (0), so a whole number is exact
    # an empty reference cell requires nothing
    (None, None, True),
    ("12.9", None, True),
    # true/false and text
    (True, True, True),
    ("t", True, True),
    (False, True, False),
    ("bathroom", "bathroom", True),
    ("Bathroom", "bathroom", False),
    (None, "5.5", False),
])
def test_values_match(model, reference, expected):
    assert values_match(model, reference) is expected


# 2. One query against one accepted reference

Q1_REFERENCE = (["sensors_total", "sensors_online"], [[335, 304]])
Q1_ACCEPT = Accept(query="main", columns=("sensors_total", "sensors_online"))
# Like Q10: all buildings ranked, the answer is the first.
RANKED = (["building_id", "pct"], [[5, "40.2057"], [12, "38.0598"], [4, "34.3643"]])
WORST = Accept(query="main", columns=("pct",), first=1)
ALL_RANKED = Accept(query="main", columns=("pct",))


def model(columns, *rows):
    return (columns, [dict(zip(columns, row, strict=True)) for row in rows])


def test_names_and_order_of_columns_dont_matter():
    fetched = model(["online", "total"], ["304", "335"])
    assert matching_mappings(fetched, Q1_ACCEPT, Q1_REFERENCE) == [("total", "online")]


def test_an_extra_column_is_allowed():
    fetched = model(["total", "online", "offline"], ["335", "304", "14"])
    assert matching_mappings(fetched, Q1_ACCEPT, Q1_REFERENCE) == [("total", "online")]


def test_a_wrong_number_doesnt_match():
    fetched = model(["total", "online"], ["335", "321"])  # online without leaving out silent ones
    assert matching_mappings(fetched, Q1_ACCEPT, Q1_REFERENCE) == []


def test_part_1_every_fetched_row_must_be_in_the_reference():
    fetched = model(["pct"], ["40.21"], ["12.5"])  # 12.5 is not any building's value
    assert matching_mappings(fetched, ALL_RANKED, RANKED) == []


def test_part_1_checks_whole_rows_not_single_values():
    # The answer (the worst building) is there, but the extra row pairs building 12 with building
    # 4's value: every value exists in its column, only the whole row is wrong.
    accept = Accept(query="main", columns=("building_id", "pct"), first=1)
    fetched = model(["id", "pct"], [5, "40.21"], [12, "34.36"])
    assert matching_mappings(fetched, accept, RANKED) == []
    right = model(["id", "pct"], [5, "40.21"], [12, "38.06"])
    assert matching_mappings(right, accept, RANKED) == [("id", "pct")]


def test_part_2_the_answer_rows_must_be_there():
    only_two = model(["pct"], ["40.21"], ["38.06"])
    assert matching_mappings(only_two, ALL_RANKED, RANKED) == []  # all rows are the answer
    assert matching_mappings(only_two, WORST, RANKED) == [("pct",)]  # the worst is there


def test_a_ranking_without_the_first_row_is_wrong():
    fetched = model(["pct"], ["38.06"], ["34.36"])
    assert matching_mappings(fetched, WORST, RANKED) == []


def test_a_repeated_row_counts_once():
    fetched = model(["unit", "pct"], [1, "40.21"], [2, "40.21"], [3, "38.06"], [4, "34.36"])
    assert matching_mappings(fetched, ALL_RANKED, RANKED) == [("pct",)]


def test_where_picks_the_answer_rows():
    reference = (["building_id", "pct_missing", "cannot_trust"],
                 [[33, "3.26", False], [34, "13.08", True]])
    accept = Accept(query="main", columns=("pct_missing",), where={"cannot_trust": True})
    assert matching_mappings(model(["pct"], ["13.1"]), accept, reference) == [("pct",)]
    assert matching_mappings(model(["pct"], ["3.3"]), accept, reference) == []


# 3. One run

Q1 = Question(id="01", customer=2, question="", tests="", reference={"main": ""},
              accept=(Q1_ACCEPT,))
Q16 = Question(id="16", customer=7, question="", tests="", reference={},
               expected="cannot_answer")


def log(*tables):
    """A run log with one successful SQL attempt per table."""
    return {"attempts": [
        {"attempt": i, "result": {"ok": True, "columns": columns, "rows": rows}}
        for i, (columns, rows) in enumerate(tables, start=1)
    ]}


def test_a_call_that_cant_be_read_is_wrong_also_after_a_right_query():
    run = log(model(["total", "online"], ["335", "304"]))
    assert score_run(Q1, run, {"main": Q1_REFERENCE}).verdict == "correct"
    run["modelError"] = {"message": "Failed to parse tool call arguments as JSON"}
    score = score_run(Q1, run, {"main": Q1_REFERENCE})
    assert score.verdict == "wrong"
    assert "could not be read" in score.reason


def test_correct_when_one_query_matches():
    score = score_run(Q1, log(model(["total", "online"], ["335", "304"])), {"main": Q1_REFERENCE})
    assert (score.verdict, score.reference, score.attempt) == ("correct", "main", "1")


def test_any_successful_query_counts():
    run = log(model(["n"], ["999"]), model(["total", "online"], ["335", "304"]))
    assert score_run(Q1, run, {"main": Q1_REFERENCE}).attempt == "2"


def test_a_one_row_answer_may_be_split_over_queries():
    run = log(model(["total"], ["335"]), model(["online"], ["304"]))
    score = score_run(Q1, run, {"main": Q1_REFERENCE})
    assert score.verdict == "correct"
    assert "split" in score.reason


def test_a_split_with_a_wrong_number_is_wrong():
    run = log(model(["total"], ["335"]), model(["online"], ["321"]))
    assert score_run(Q1, run, {"main": Q1_REFERENCE}).verdict == "wrong"


def test_a_multi_row_answer_split_over_queries_goes_to_hand_check():
    question = Question(id="10", customer=2, question="", tests="", reference={"main": ""},
                        accept=(ALL_RANKED,))
    run = log(model(["pct"], ["40.21"]), model(["pct", "other"], ["38.06", "1"], ["34.36", "2"]))
    assert score_run(question, run, {"main": RANKED}).verdict == "hand_check"


def test_more_than_one_column_mapping_goes_to_hand_check():
    question = Question(id="x", customer=1, question="", tests="", reference={"main": ""},
                        accept=(Accept(query="main", columns=("n",)),))
    run = log(model(["a", "b"], ["0", "0"]))  # both columns could be n
    score = score_run(question, run, {"main": (["n"], [[0]])})
    assert score.verdict == "hand_check"


def test_no_successful_query_is_wrong():
    assert score_run(Q1, {"attempts": []}, {"main": Q1_REFERENCE}).verdict == "wrong"


def test_a_question_the_database_cant_answer_is_left_out():
    assert score_run(Q16, log(model(["heating"], ["oil"])), {}).verdict == "left_out"


# 4. A results folder


def test_score_results_writes_scores_and_keeps_hand_verdicts(tmp_path):
    questions = tmp_path / "questions.toml"
    questions.write_text('''
question_set = "t"

[[question]]
id = "01"
customer = 2
question = "Hvor mange sensorer?"
tests = ""

[question.reference]
main = "SELECT 1"

[[question.accept]]
query = "main"
columns = ["sensors_total", "sensors_online"]
''', encoding="utf-8")
    (tmp_path / "reference_results.json").write_text(json.dumps({"questions": {"01": {
        "queries": {"main": {"columns": Q1_REFERENCE[0], "rows": Q1_REFERENCE[1]}}}}}))
    results = tmp_path / "results"
    (results / "logs").mkdir(parents=True)
    (results / "logs" / "a.json").write_text(json.dumps(log(model(["t", "o"], ["335", "321"]))))
    with (results / "runs.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=["round", "question_set", "question_id",
                                                  "customer_id", "access", "run_id",
                                                  "log_file", "error"])
        writer.writeheader()
        writer.writerow({"round": "1", "question_set": "t", "question_id": "01", "run_id": "a",
                         "log_file": "logs/a.json", "error": "", "customer_id": "2",
                         "access": "a"})
        writer.writerow({"round": "1", "question_set": "t", "question_id": "01", "run_id": "",
                         "log_file": "", "error": "HTTP 500", "customer_id": "2", "access": "a"})

    rows = score_results(results, questions)
    assert [r["verdict"] for r in rows] == ["wrong", "failed"]
    assert [r["access"] for r in rows] == ["a", "a"]  # a failed run too: it has no run ID

    # Emil fills in a hand verdict; scoring again keeps it.
    with (results / "scores.csv").open(newline="", encoding="utf-8") as file:
        saved = list(csv.DictReader(file))
    saved[0]["hand_verdict"] = "wrong"
    with (results / "scores.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(saved[0]))
        writer.writeheader()
        writer.writerows(saved)
    assert score_results(results, questions)[0]["hand_verdict"] == "wrong"


# The month, week or day must fit too (ADR-010 Amendment 4)


@pytest.mark.parametrize(("value", "kind", "column", "expected"), [
    ("2026-09-01T00:00:00.000Z", "month", "x", (2026, 9)),
    ("2026-09-01 00:00:00", "month", "x", (2026, 9)),
    ("2026-09", "month", "x", (2026, 9)),
    ("September", "month", "x", (None, 9)),
    ("sep", "month", "x", (None, 9)),
    ("oktober 2026", "month", "x", (2026, 10)),
    ("October", "month", "x", (None, 10)),
    (9, "month", "month", (None, 9)),
    ("9", "month", "måned", (None, 9)),
    (9, "month", "buildings", None),  # a bare number only counts in a column named as the period
    (13, "month", "month", None),
    ("bathroom", "month", "month", None),
    (None, "month", "month", None),
    ("2026-13-01", "month", "month", None),
    # weeks are ISO weeks: any day in the week will do
    ("2026-08-31T00:00:00", "week", "x", (2026, 36)),
    ("2026-09-06", "week", "x", (2026, 36)),
    ("2026-W36", "week", "x", (2026, 36)),
    ("uge 36", "week", "week", (None, 36)),
    (36, "week", "ugenummer", (None, 36)),
    (36, "week", "sensors", None),
    # a day needs its month
    ("2026-11-02", "day", "x", (2026, 306)),
    (2, "day", "day", None),
])
def test_read_period(value, kind, column, expected):
    assert read_period(value, kind, column) == expected


MONTHLY = (["month", "avg"], [["2026-09-01T00:00:00", "1.2345"], ["2026-10-01T00:00:00", "1.5"],
                              ["2026-11-01T00:00:00", "1.9"]])
TREND = Question(id="t", customer=1, question="?", tests="?", reference={"main": "SELECT 1"},
                 accept=(Accept(query="main", columns=("avg",), period="month"),))


def verdict(question, reference, columns, *rows):
    result = {"ok": True, "columns": columns,
              "rows": [dict(zip(columns, row, strict=True)) for row in rows]}
    log = {"attempts": [{"attempt": 1, "result": result}]}
    return score_run(question, log, {"main": reference})


@pytest.mark.parametrize("months", [
    ("2026-09", "2026-10", "2026-11"), (9, 10, 11), ("September", "Oktober", "November"),
])
def test_right_numbers_on_the_right_months(months):
    rows = zip(months, ("1.23", "1.5", "1.9"), strict=True)
    assert verdict(TREND, MONTHLY, ["month", "avg"], *rows).verdict == "correct"


@pytest.mark.parametrize("months", [
    ("2026-08", "2026-09", "2026-10"),  # all shifted
    ("2026-10", "2026-09", "2026-11"),  # two swapped
    ("2025-09", "2025-10", "2025-11"),  # another year
])
def test_right_numbers_on_the_wrong_month_are_wrong(months):
    score = verdict(TREND, MONTHLY, ["month", "avg"], *zip(months, ("1.23", "1.5", "1.9"),
                                                           strict=True))
    assert score.verdict == "wrong"
    assert "wrong month" in score.reason


def test_a_missing_or_unreadable_month_goes_to_hand_check():
    assert verdict(TREND, MONTHLY, ["avg"], ["1.23"], ["1.5"], ["1.9"]).verdict == "hand_check"
    rows = [["første", "1.23"], ["anden", "1.5"], ["tredje", "1.9"]]
    assert verdict(TREND, MONTHLY, ["month", "avg"], *rows).verdict == "hand_check"


def test_another_date_column_is_not_a_wrong_month():
    rows = [["2026-01-01", "1.23"], ["2026-01-01", "1.5"], ["2026-01-01", "1.9"]]
    assert verdict(TREND, MONTHLY, ["installed", "avg"], *rows).verdict == "hand_check"


def test_wrong_numbers_on_the_right_months_stay_wrong():
    rows = [["2026-09", "7.1"], ["2026-10", "1.5"], ["2026-11", "1.9"]]
    assert verdict(TREND, MONTHLY, ["month", "avg"], *rows).verdict == "wrong"


# The right answer is "none" (ADR-010 Amendment 5)

SHARES = (["building_id", "pct"], [[11, "3.1462"], [9, "1.9281"]])
NONE = Question(id="n", customer=1, question="?", tests="?", reference={"main": "SELECT 1"},
                accept=(Accept(query="main", columns=("pct",), answer_is_none=True),))


@pytest.mark.parametrize(("columns", "rows", "expected"), [
    (["id", "pct"], [[11, "3.15"], [9, "1.93"]], "correct"),  # every building with its share
    (["id"], [], "hand_check"),  # an empty result: right, or a query that finds nothing
    (["n"], [["0"]], "hand_check"),  # a count of 0
    (["id", "pct"], [[11, "3.15"]], "hand_check"),  # only some of the rows
    (["id", "pct"], [[11, "31.5"], [9, "19.3"]], "wrong"),
])
def test_when_the_right_answer_is_none(columns, rows, expected):
    assert verdict(NONE, SHARES, columns, *rows).verdict == expected


def test_an_empty_result_is_still_wrong_when_there_is_an_answer():
    assert verdict(TREND, MONTHLY, ["month", "avg"]).verdict == "wrong"
