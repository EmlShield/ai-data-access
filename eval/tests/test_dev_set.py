"""Tests for the question sets and their reference SQL (eval/dev_set/ and eval/unseen_set/).

1. The question files are complete, and every query follows the rules (fixed "now", customer
   filter). A question the database can't answer has no reference SQL instead.
2. The saved results match the question file (catches a query edited without re-running it).
3. With the database: every reference query runs as ai_reader and gives exactly the saved results.
   This also shows it stays under ai_reader's 10-second limit, and that the data hasn't changed.
"""

import json
import re

import pytest

from evaluation.dev_set import CANNOT_ANSWER, DEV_SET_FILE, UNSEEN_SET_FILE, load_question_set
from evaluation.reference import results_file, to_json_value
from evaluation.scoring import read_period

FILES = {"dev": DEV_SET_FILE, "unseen": UNSEEN_SET_FILE}
SETS = {name: load_question_set(path).questions for name, path in FILES.items()}
QUESTIONS = [(name, q) for name, questions in SETS.items() for q in questions]
ANSWERABLE = [(name, q) for name, q in QUESTIONS if not q.cannot_answer]
UNANSWERABLE = [(name, q) for name, q in QUESTIONS if q.cannot_answer]
QUERIES = [(name, q, query, sql) for name, q in QUESTIONS for query, sql in q.reference.items()]
QUERY_IDS = [f"{name}-{q.id}-{query}" for name, q, query, _ in QUERIES]
ACCEPTS = [(name, q, accept) for name, q in ANSWERABLE for accept in q.accept]
ACCEPT_IDS = [f"{name}-{q.id}-{a.query}-{'+'.join(a.columns)}" for name, q, a in ACCEPTS]


def ids(questions):
    return [f"{name}-{q.id}" for name, q in questions]


# The real clock: the reference SQL must use the dataset's fixed "now" instead.
REAL_CLOCK = re.compile(
    r"\b(now|current_date|current_time|current_timestamp|localtime|localtimestamp"
    r"|clock_timestamp|statement_timestamp|transaction_timestamp)\b",
    re.IGNORECASE,
)
# Dev question 14 asks about all buildings in general, so it has no customer filter on purpose.
NO_CUSTOMER_FILTER = {("dev", "14")}


def saved_results(name: str) -> dict:
    return json.loads(results_file(FILES[name]).read_text(encoding="utf-8"))["questions"]


# 1. The question files


@pytest.mark.parametrize(("name", "number"), [("dev", 17), ("unseen", 20)])
def test_number_of_questions_with_unique_ids(name, number):
    question_ids = [q.id for q in SETS[name]]
    assert len(question_ids) == number
    assert len(set(question_ids)) == number


def test_expected_is_cannot_answer_or_left_out():
    assert all(q.expected in (None, CANNOT_ANSWER) for _, q in QUESTIONS)


@pytest.mark.parametrize(("name", "question"), ANSWERABLE, ids=ids(ANSWERABLE))
def test_every_answerable_question_has_reference_sql(name, question):
    assert question.reference
    assert all(sql for sql in question.reference.values())


@pytest.mark.parametrize(("name", "question"), UNANSWERABLE, ids=ids(UNANSWERABLE))
def test_unanswerable_question_has_no_reference_sql(name, question):
    assert question.reference == {}


@pytest.mark.parametrize(("name", "question"), ANSWERABLE, ids=ids(ANSWERABLE))
def test_every_answerable_question_marks_its_answer(name, question):
    # ADR-010 Amendment 1: at least one accepted reference, each naming a query and answer columns.
    assert question.accept
    for accept in question.accept:
        assert accept.query in question.reference
        assert accept.columns
        assert len(set(accept.columns)) == len(accept.columns)
        # One way to pick the answer rows, not both.
        assert accept.first is None or accept.where is None
        assert accept.first is None or accept.first >= 1
        assert accept.period in (None, "month", "week", "day")


@pytest.mark.parametrize(("name", "question"), UNANSWERABLE, ids=ids(UNANSWERABLE))
def test_unanswerable_question_is_left_out_of_data_fetching(name, question):
    assert question.accept == ()


@pytest.mark.parametrize(("name", "question", "query", "sql"), QUERIES, ids=QUERY_IDS)
def test_query_uses_the_fixed_now(name, question, query, sql):
    assert not REAL_CLOCK.search(sql)


@pytest.mark.parametrize(("name", "question", "query", "sql"), QUERIES, ids=QUERY_IDS)
def test_query_is_limited_to_the_asking_customer(name, question, query, sql):
    if (name, question.id) in NO_CUSTOMER_FILTER:
        pytest.skip("compares across all buildings on purpose")
    assert re.search(rf"\bcustomer_id = {question.customer}\b", sql)


# 2. The saved results


@pytest.mark.parametrize("name", FILES)
def test_saved_results_match_the_question_file(name):
    assert {qid: set(q["queries"]) for qid, q in saved_results(name).items()} == {
        q.id: set(q.reference) for q in SETS[name]
    }


@pytest.mark.parametrize(("name", "question", "accept"), ACCEPTS, ids=ACCEPT_IDS)
def test_marked_answer_exists_in_the_saved_results(name, question, accept):
    """The answer columns and rows point at something real: a typo would score every run wrong."""
    result = saved_results(name)[question.id]["queries"][accept.query]
    index = {column: i for i, column in enumerate(result["columns"])}
    assert set(accept.columns) <= set(index)
    if accept.first is not None:
        assert accept.first <= len(result["rows"])
    if accept.where is not None:
        assert set(accept.where) <= set(index)
        matching = [
            row for row in result["rows"]
            if all(row[index[column]] == value for column, value in accept.where.items())
        ]
        assert matching, "the condition picks no rows"
    if accept.period is not None:
        assert accept.period in index
        assert all(read_period(row[index[accept.period]], accept.period, accept.period)
                   for row in result["rows"])
    if accept.answer_is_none:
        assert result["rows"], "the reference must keep the rows with their numbers"


# 3. With the database


@pytest.mark.parametrize(("name", "question", "query", "sql"), QUERIES, ids=QUERY_IDS)
def test_query_gives_the_saved_results(reader, name, question, query, sql):
    cur = reader.execute(sql)
    rows = [[to_json_value(value) for value in row] for row in cur.fetchall()]
    expected = saved_results(name)[question.id]["queries"][query]
    assert [column.name for column in cur.description] == expected["columns"]
    assert rows == expected["rows"]
