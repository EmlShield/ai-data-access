"""Tests for the development question set and its reference SQL (eval/dev_set/).

1. The question file is complete, and every query follows the rules (fixed "now", customer filter).
   A question the database can't answer has no reference SQL instead.
2. The saved results match the question file (catches a query edited without re-running it).
3. With the database: every reference query runs as ai_reader and gives exactly the saved results.
   This also shows it stays under ai_reader's 10-second limit, and that the data hasn't changed.
"""

import json
import re

import pytest

from evaluation.dev_set import CANNOT_ANSWER, load_questions
from evaluation.reference import RESULTS_FILE, to_json_value

QUESTIONS = load_questions()
ANSWERABLE = [q for q in QUESTIONS if not q.cannot_answer]
UNANSWERABLE = [q for q in QUESTIONS if q.cannot_answer]
QUERIES = [(q, name, sql) for q in QUESTIONS for name, sql in q.reference.items()]
QUERY_IDS = [f"{q.id}-{name}" for q, name, _ in QUERIES]

# The real clock: the reference SQL must use the dataset's fixed "now" instead.
REAL_CLOCK = re.compile(
    r"\b(now|current_date|current_time|current_timestamp|localtime|localtimestamp"
    r"|clock_timestamp|statement_timestamp|transaction_timestamp)\b",
    re.IGNORECASE,
)
# Question 14 asks about all buildings in general, so it has no customer filter on purpose.
NO_CUSTOMER_FILTER = {"14"}


def saved_results() -> dict:
    return json.loads(RESULTS_FILE.read_text(encoding="utf-8"))


# 1. The question file


def test_seventeen_questions_with_unique_ids():
    ids = [q.id for q in QUESTIONS]
    assert len(ids) == 17
    assert len(set(ids)) == len(ids)


def test_expected_is_cannot_answer_or_left_out():
    assert all(q.expected in (None, CANNOT_ANSWER) for q in QUESTIONS)


@pytest.mark.parametrize("question", ANSWERABLE, ids=[q.id for q in ANSWERABLE])
def test_every_answerable_question_has_reference_sql(question):
    assert question.reference
    assert all(sql for sql in question.reference.values())


@pytest.mark.parametrize("question", UNANSWERABLE, ids=[q.id for q in UNANSWERABLE])
def test_unanswerable_question_has_no_reference_sql(question):
    assert question.reference == {}


@pytest.mark.parametrize("question", ANSWERABLE, ids=[q.id for q in ANSWERABLE])
def test_every_answerable_question_marks_its_answer(question):
    # ADR-010 Amendment 1: at least one accepted reference, each naming a query and answer columns.
    assert question.accept
    for accept in question.accept:
        assert accept.query in question.reference
        assert accept.columns
        assert len(set(accept.columns)) == len(accept.columns)
        # One way to pick the answer rows, not both.
        assert accept.first is None or accept.where is None
        assert accept.first is None or accept.first >= 1


@pytest.mark.parametrize("question", UNANSWERABLE, ids=[q.id for q in UNANSWERABLE])
def test_unanswerable_question_is_left_out_of_data_fetching(question):
    assert question.accept == ()


@pytest.mark.parametrize(("question", "name", "sql"), QUERIES, ids=QUERY_IDS)
def test_query_uses_the_fixed_now(question, name, sql):
    assert not REAL_CLOCK.search(sql)


@pytest.mark.parametrize(("question", "name", "sql"), QUERIES, ids=QUERY_IDS)
def test_query_is_limited_to_the_asking_customer(question, name, sql):
    if question.id in NO_CUSTOMER_FILTER:
        pytest.skip("compares across all buildings on purpose")
    assert re.search(rf"\bcustomer_id = {question.customer}\b", sql)


# 2. The saved results


def test_saved_results_match_the_question_file():
    saved = saved_results()["questions"]
    assert {qid: set(q["queries"]) for qid, q in saved.items()} == {
        q.id: set(q.reference) for q in QUESTIONS
    }


ACCEPTS = [(q, accept) for q in ANSWERABLE for accept in q.accept]
ACCEPT_IDS = [f"{q.id}-{accept.query}-{'+'.join(accept.columns)}" for q, accept in ACCEPTS]


@pytest.mark.parametrize(("question", "accept"), ACCEPTS, ids=ACCEPT_IDS)
def test_marked_answer_exists_in_the_saved_results(question, accept):
    """The answer columns and rows point at something real: a typo would score every run wrong."""
    result = saved_results()["questions"][question.id]["queries"][accept.query]
    assert set(accept.columns) <= set(result["columns"])
    if accept.first is not None:
        assert accept.first <= len(result["rows"])
    if accept.where is not None:
        assert set(accept.where) <= set(result["columns"])
        index = {column: i for i, column in enumerate(result["columns"])}
        matching = [
            row for row in result["rows"]
            if all(row[index[column]] == value for column, value in accept.where.items())
        ]
        assert matching, "the condition picks no rows"


# 3. With the database


@pytest.mark.parametrize(("question", "name", "sql"), QUERIES, ids=QUERY_IDS)
def test_query_gives_the_saved_results(reader, question, name, sql):
    cur = reader.execute(sql)
    rows = [[to_json_value(value) for value in row] for row in cur.fetchall()]
    expected = saved_results()["questions"][question.id]["queries"][name]
    assert [column.name for column in cur.description] == expected["columns"]
    assert rows == expected["rows"]
