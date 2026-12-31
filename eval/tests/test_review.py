"""The review of the hand checks: the draw, the checker's verdicts and the blind check."""

import csv
import io
import json
from collections import Counter

import pytest

from evaluation.review import (
    BLIND_CSV,
    BLIND_FIELDS,
    COMPARISON_FILE,
    DRAW_FILE,
    FINAL_CSV,
    NO_SECTION,
    NOTHING,
    RESULTS_FILE,
    REVIEW_CSV,
    REVIEW_FIELDS,
    VERDICT_FIELDS,
    VERDICTS_CSV,
    check_question,
    compare,
    comparison_text,
    draw,
    write_blind,
    write_final,
    write_review,
)
from evaluation.runner import FIELDS, RUNS_CSV
from evaluation.text_numbers import FIELDS as NUMBER_FIELDS
from evaluation.text_numbers import NUMBERS_CSV


def run(question, access, round_no, error=""):
    return {"round": str(round_no), "question_set": "test", "question_id": question,
            "customer_id": "1", "access": access,
            "run_id": "" if error else f"run-{question}-{access}-{round_no}",
            "log_file": "", "error": error}


def evaluation(questions, rounds=5):
    return [run(f"{q:02}", access, round_no) for round_no in range(1, rounds + 1)
            for access in "ab" for q in range(1, questions + 1)]


def save(folder, rows):
    folder.mkdir(exist_ok=True)
    with (folder / RUNS_CSV).open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return folder


def ids(runs):
    return [r["run_id"] for r in runs]


@pytest.mark.parametrize(("questions", "blind", "review"), [(20, 20, 20), (17, 17, 17)])
def test_10_percent_blind_and_10_percent_review(tmp_path, questions, blind, review):
    result = draw(save(tmp_path, evaluation(questions)), seed=1)
    assert (result["runs"], len(result["blind"]), len(result["review"])) == (
        questions * 10, blind, review)


def test_with_3_rounds_24_of_the_120_runs_are_drawn(tmp_path):
    result = draw(save(tmp_path, evaluation(20, rounds=3)), seed=1)
    assert (result["runs"], len(result["blind"]), len(result["review"])) == (120, 12, 12)


def test_no_run_is_in_both_groups(tmp_path):
    for seed in range(20):  # one seed could avoid an overlap by luck
        result = draw(save(tmp_path / str(seed), evaluation(20)), seed)
        assert len(set(ids(result["blind"]) + ids(result["review"]))) == 40


def test_the_same_seed_draws_the_same_runs_whatever_the_order_in_the_file(tmp_path):
    rows = evaluation(20)
    first = draw(save(tmp_path / "one", rows), seed=7)
    second = draw(save(tmp_path / "two", rows[::-1]), seed=7)
    other_seed = draw(save(tmp_path / "three", rows), seed=8)
    assert (first["blind"], first["review"]) == (second["blind"], second["review"])
    assert first["blind"] != other_seed["blind"]


def test_the_seed_and_the_runs_are_saved(tmp_path):
    result = draw(save(tmp_path, evaluation(20)), seed=7)
    saved = json.loads((tmp_path / DRAW_FILE).read_text(encoding="utf-8"))
    assert saved == result
    assert saved["seed"] == 7
    assert saved["blind"][0].keys() == {"question_id", "access", "round", "run_id"}


def test_no_second_draw(tmp_path):
    draw(save(tmp_path, evaluation(20)), seed=7)
    before = (tmp_path / DRAW_FILE).read_bytes()
    with pytest.raises(FileExistsError, match="already drawn"):
        draw(tmp_path, seed=8)
    assert (tmp_path / DRAW_FILE).read_bytes() == before


def test_an_unfinished_evaluation_is_not_drawn_from(tmp_path):
    rows = evaluation(20)
    stopped = rows[:-1]
    failed = [*rows[:-1], run("20", "b", 5, error="HTTP 500")]
    for number, unfinished in enumerate((stopped, failed, [])):
        folder = save(tmp_path / str(number), unfinished)
        with pytest.raises(ValueError, match="isn't finished"):
            draw(folder, seed=7)
        assert not (folder / DRAW_FILE).exists()


def test_a_failed_run_that_was_asked_again_counts_once(tmp_path):
    rows = [run("01", "a", 1, error="HTTP 500"), *evaluation(20)]
    assert draw(save(tmp_path, rows), seed=7)["runs"] == 200


# The checker's verdicts and the blind check: 2 questions x (a) and (b) x 5 rounds = 20 runs, so 2
# blind runs: with seed 1, one of each question. The database can't answer question 02.

QUESTIONS = """
question_set = "test"
[[question]]
id = "01"
customer = 1
question = "?"
tests = "-"
[[question]]
id = "02"
customer = 1
question = "?"
tests = "-"
expected = "cannot_answer"
"""


def write_csv(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields, restval="")
        writer.writeheader()
        writer.writerows(rows)


def verdict(run_row, part, statement="", checker_verdict="correct", **more):
    return {**{field: run_row[field] for field in ("question_id", "access", "round", "run_id")},
            "part": part, "statement": statement, "checker_verdict": checker_verdict, **more}


@pytest.fixture
def checked(tmp_path):
    """A results folder with a complete verdicts.csv, and its rows, so a test can change them."""
    runs = evaluation(2)
    save(tmp_path, runs)
    (tmp_path / "questions.toml").write_text(QUESTIONS, encoding="utf-8")
    write_csv(tmp_path / NUMBERS_CSV, NUMBER_FIELDS, [
        {"run_id": r["run_id"], "number": number, "verdict": kind}
        for r in runs for number, kind in (("4,4", "hand_check"), ("12", "found"))])
    rows = []
    for r in runs:
        rows += [verdict(r, "number", "4,4", "wrong", note="secret note"),
                 verdict(r, "wrong_building", checker_verdict="wrong", note="secret note"),
                 verdict(r, "order"),
                 verdict(r, "judgement", "it is too humid", section="secret section"),
                 verdict(r, "judgement", "it is too cold", "wrong", section=NO_SECTION),
                 verdict(r, "advice", checker_verdict=NOTHING)]
        if r["question_id"] == "02":
            rows.append(verdict(r, "cannot_answer"))
    draw(tmp_path, seed=1)
    return tmp_path, rows


def blind(folder, rows):
    """The rows of blind.csv."""
    write_csv(folder / VERDICTS_CSV, VERDICT_FIELDS, rows)
    write_blind(folder, folder / "questions.toml")
    return read_csv(folder / BLIND_CSV)


def read_csv(path):
    text = path.read_text(encoding="utf-8-sig")
    delimiter = ";" if ";" in text.splitlines()[0] else ","
    return list(csv.DictReader(io.StringIO(text), delimiter=delimiter))


def test_the_blind_file_has_only_the_blind_runs_and_all_their_statements(checked):
    folder, rows = checked
    result = blind(folder, rows)
    drawn = json.loads((folder / DRAW_FILE).read_text(encoding="utf-8"))["blind"]
    assert {r["run_id"] for r in result} == set(ids(drawn))
    shown = [(r["part"], r["statement"].removeprefix("the number ")) for r in result]
    assert sorted(shown) == sorted(
        (r["part"], r["statement"]) for r in rows if r["run_id"] in ids(drawn))
    assert [r["row"] for r in result] == [str(number) for number in range(1, 14)]


def test_a_danish_spreadsheet_opens_the_blind_file_in_columns(checked):
    folder, rows = checked
    blind(folder, rows)
    data = (folder / BLIND_CSV).read_bytes()
    assert data.startswith(b"\xef\xbb\xbfrow;question_id;")
    assert ";the number 4,4;" in data.decode("utf-8-sig")  # 4.4 alone would become 4 April


def test_the_blind_file_shows_nothing_of_what_the_checker_decided(checked):
    folder, rows = checked
    blind(folder, rows)
    text = (folder / BLIND_CSV).read_text(encoding="utf-8")
    assert "it is too humid" in text
    # "wrong;" with the semicolon is a verdict; without it, it would match the part wrong_building.
    for hidden in ("correct", "wrong;", NOTHING, NO_SECTION, "secret"):
        assert hidden not in text


def test_a_blind_file_is_never_written_over(checked):
    folder, rows = checked
    blind(folder, rows)
    with pytest.raises(FileExistsError, match="your verdicts"):
        blind(folder, rows)


@pytest.mark.parametrize("part", ["number", "cannot_answer", "wrong_building", "order",
                                  "judgement", "advice"])
def test_a_missing_verdict_stops_it(checked, part):
    folder, rows = checked
    of_part = [r for r in rows if r["part"] == part]
    run_id = of_part[0]["run_id"]
    with pytest.raises(ValueError, match="problems in verdicts.csv"):
        blind(folder, [r for r in rows if (r["run_id"], r["part"]) != (run_id, part)])
    assert not (folder / BLIND_CSV).exists()


@pytest.mark.parametrize(("part", "change", "message"), [
    ("order", {"checker_verdict": "maybe"}, "can't have the verdict 'maybe'"),
    ("number", {"checker_verdict": NOTHING}, "number can't have the verdict"),
    ("order", {"part": "ordre"}, "the part 'ordre' doesn't exist"),
    ("wrong_building", {"statement": "24 has the number of 25"}, "must have an empty statement"),
    ("cannot_answer", {"statement": "doesn't say so"}, "must have an empty statement"),
    ("judgement", {"statement": ""}, "judgement needs a statement"),
    ("advice", {"statement": "open a window"}, "advice needs a statement, or"),
    ("judgement", {"section": ""}, "judgement needs a section, or 'none'"),
    ("judgement", {"section": " "}, "judgement needs a section, or 'none'"),
    ("judgement", {"section": "none"}, "without a supporting section must be wrong"),
    ("judgement", {"section": "None "}, "without a supporting section must be wrong"),
    ("advice", {"statement": "open a window", "checker_verdict": "correct"},
     "advice needs a section"),
    ("number", {"statement": "5,5"}, "'5,5' has a verdict but isn't open"),
    ("order", {"run_id": "unknown"}, "this run isn't in runs.csv"),
    ("order", {"round": "4"}, "this run isn't in runs.csv"),
])
def test_a_verdict_that_is_not_valid_stops_it(checked, part, change, message):
    folder, rows = checked
    next(r for r in rows if r["part"] == part).update(change)
    with pytest.raises(ValueError, match=message):
        blind(folder, rows)


def test_a_statement_can_be_wrong_even_if_a_section_is_about_it(checked):
    folder, rows = checked
    next(r for r in rows if r["part"] == "judgement").update(checker_verdict="wrong")
    assert blind(folder, rows)


@pytest.mark.parametrize(("part", "extra", "message"), [
    ("order", {}, "2 rows for order, there must be 1"),
    ("judgement", {}, "the same judgement twice"),
    ("judgement", {"statement": "", "checker_verdict": NOTHING}, "both nothing_to_check and"),
    ("order", {"part": "cannot_answer"}, "but the database can answer the question"),
])
def test_a_row_too_many_stops_it(checked, part, extra, message):
    folder, rows = checked
    with pytest.raises(ValueError, match=message):
        blind(folder, [*rows, {**next(r for r in rows if r["part"] == part), **extra}])


def check(folder, rows, question, **more):
    write_csv(folder / VERDICTS_CSV, VERDICT_FIELDS, rows)
    return check_question(folder, question, folder / "questions.toml", **more)


def test_one_question_is_checked_while_the_others_are_missing(checked):
    folder, rows = checked
    first = [r for r in rows if r["question_id"] == "01"]
    assert check(folder, first, "01") == (
        "Question 01 is complete: 10 number, 10 wrong_building, 10 order, 20 judgement, 10 advice. "
        "Without verdicts: 02")
    assert check(folder, rows, "02").endswith("Without verdicts: none")
    with pytest.raises(ValueError, match="question 02, access a, round 1: 0 rows for order"):
        check(folder, first, "02")
    with pytest.raises(ValueError, match="no runs of question 1"):
        check(folder, first, "1")


@pytest.mark.parametrize("change", [{"question_id": "02"}, {"run_id": "unknown"}])
def test_a_wrong_question_or_run_id_is_found_in_the_question(checked, change):
    folder, rows = checked
    rows[2].update(change)
    with pytest.raises(ValueError, match="this run isn't in runs.csv"):
        check(folder, rows, "01")


def test_without_the_context_files_judgement_and_advice_are_not_required(checked):
    folder, rows = checked
    rest = [r for r in rows if r["part"] not in ("judgement", "advice")]
    assert check(folder, rest, "01", without_context=True)
    with pytest.raises(ValueError, match="no row for judgement"):
        check(folder, rest, "01")
    with pytest.raises(ValueError, match="0 rows for order"):
        check(folder, [r for r in rest if r["part"] != "order"], "01", without_context=True)


# The comparison. In both blind runs the checker says:
#     number wrong, wrong_building wrong, order correct, judgement correct + wrong, advice nothing
# and in the run of question 02 also cannot_answer correct. So there are 4 statements in judgement
# and advice, and 7 in the other checks.

STATEMENTS, OTHER = "judgement and advice", "the other checks"


@pytest.fixture
def agreed(checked):
    """The results folder and the blind rows, filled in with the checker's own verdicts."""
    folder, rows = checked
    listed = blind(folder, rows)
    for row in listed:
        row["verdict"] = {
            "number": "wrong", "wrong_building": "wrong", "advice": NOTHING,
        }.get(row["part"], "wrong" if row["statement"] == "it is too cold" else "correct")
    return folder, listed


def of(rows, part):
    return next(r for r in rows if r["part"] == part)


def added(rows, **change):
    return {**rows[0], "row": "", "part": "advice", "statement": "open a window",
            "verdict": "wrong", **change}


def filled_in(folder, rows):
    write_csv(folder / BLIND_CSV, BLIND_FIELDS, rows)
    return compare(folder, folder / "questions.toml")


def test_full_agreement_is_0_percent_and_nothing_to_check_is_not_a_statement(agreed):
    folder, rows = agreed
    result = filled_in(folder, rows)
    assert result["groups"] == {
        STATEMENTS: {"statements": 4, "different": 0, "added": 0, "percent": 0.0,
                     "above_limit": False},
        OTHER: {"statements": 7, "different": 0, "added": 0, "percent": 0.0,
                "above_limit": False}}
    assert result["parts"]["advice"] == {
        "statements": 0, "different": 0, "added": 0, "percent": None}
    assert result["disagreements"] == []


def test_different_verdicts_and_added_statements_count(agreed):
    folder, rows = agreed
    of(rows, "judgement")["verdict"] = "wrong"
    of(rows, "order")["verdict"] = "wrong"
    result = filled_in(folder, [*rows, added(rows)])
    assert result["groups"] == {
        STATEMENTS: {"statements": 5, "different": 1, "added": 1, "percent": 40.0,
                     "above_limit": True},
        OTHER: {"statements": 7, "different": 1, "added": 0, "percent": 14.3,
                "above_limit": False}}
    assert result["parts"]["judgement"] == {
        "statements": 4, "different": 1, "added": 0, "percent": 25.0}
    assert result["parts"]["advice"] == {
        "statements": 1, "different": 0, "added": 1, "percent": 100.0}
    assert {(d["part"], d["statement"], d["checker_verdict"], d["reviewer_verdict"])
            for d in result["disagreements"]} == {
        ("judgement", "it is too humid", "correct", "wrong"),
        ("order", "", "correct", "wrong"),
        ("advice", "open a window", "", "wrong")}
    assert "checker missed it, you wrong (open a window)" in comparison_text(result)


def test_correct_and_nothing_to_check_agree_for_a_whole_run_but_not_for_a_statement(agreed):
    folder, rows = agreed
    of(rows, "order")["verdict"] = NOTHING  # both say that no error was found
    of(rows, "judgement")["verdict"] = NOTHING  # not a judgement: the two see it differently
    result = filled_in(folder, rows)
    assert result["groups"][OTHER]["different"] == 0
    assert [d["part"] for d in result["disagreements"]] == ["judgement"]


def test_a_statement_written_in_the_empty_row_counts_as_different(agreed):
    folder, rows = agreed
    of(rows, "advice").update(statement="open a window", verdict="correct")
    result = filled_in(folder, rows)
    assert result["parts"]["advice"] == {
        "statements": 1, "different": 1, "added": 0, "percent": 100.0}
    assert result["disagreements"][0]["statement"] == "open a window"


@pytest.mark.parametrize(("different", "percent", "conclusion"), [
    (0, 20.0, "not above 20 %, the checker's verdicts can be used"),
    (1, 40.0, "above 20 %, so only the drawn runs count for judgement and advice")])
def test_exactly_20_percent_is_not_above_the_limit(agreed, different, percent, conclusion):
    folder, rows = agreed
    if different:
        of(rows, "judgement")["verdict"] = "wrong"
    result = filled_in(folder, [*rows, added(rows)])  # 5 statements, 1 of them added
    assert result["groups"][STATEMENTS]["percent"] == percent
    assert f"{STATEMENTS}: {conclusion}" in comparison_text(result)


def test_a_bad_result_in_one_group_does_not_hide_behind_the_other(agreed):
    folder, rows = agreed
    of(rows, "judgement")["verdict"] = "wrong"  # 1 of 4 is 25 %, but 1 of all 11 is only 9 %
    text = comparison_text(filled_in(folder, rows))
    assert f"{STATEMENTS}: above 20 %" in text
    assert f"{OTHER}: not above 20 %" in text


def test_a_group_with_nothing_to_check_gets_no_conclusion(checked):
    folder, rows = checked
    rows = [r for r in rows if r["statement"] != "it is too cold"]
    of_judgement = [r for r in rows if r["part"] == "judgement"]
    for row in of_judgement:
        row.update(statement="", section="", checker_verdict=NOTHING)
    listed = blind(folder, rows)
    for row in listed:
        row["verdict"] = NOTHING if row["part"] in ("judgement", "advice") else "correct"
    text = comparison_text(filled_in(folder, listed))
    assert f"{STATEMENTS}: nothing in the blind runs" in text
    assert f"{OTHER}: above 20 %, so only the drawn runs count for wrong_building and order" in text


def test_the_result_has_the_statement_as_the_checker_wrote_it(agreed):
    folder, rows = agreed
    of(rows, "number").update(statement="changed by the spreadsheet", verdict="correct")
    assert filled_in(folder, rows)["disagreements"][0]["statement"] == "4,4"


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp1252"])
@pytest.mark.parametrize("delimiter", [",", ";"])
def test_a_file_saved_by_a_spreadsheet_can_be_read(agreed, encoding, delimiter):
    folder, rows = agreed
    of(rows, "number")["statement"] = "changed by the spreadsheet"
    of(rows, "order")["verdict"] = " Correct "
    for row in rows:
        row["question_id"] = row["question_id"].lstrip("0")
    with (folder / BLIND_CSV).open("w", newline="", encoding=encoding) as file:
        writer = csv.DictWriter(file, BLIND_FIELDS, delimiter=delimiter)
        writer.writeheader()
        writer.writerows([*rows, added(rows, statement="åbn et vindue"), {}])
    result = compare(folder, folder / "questions.toml")
    (only,) = result["disagreements"]
    assert (only["question_id"], only["statement"]) == ("01", "åbn et vindue")


def test_a_comparison_is_saved_once(agreed):
    folder, rows = agreed
    result = filled_in(folder, rows)
    saved = (folder / COMPARISON_FILE).read_text(encoding="utf-8")
    assert json.loads(saved) == result
    of(rows, "order")["verdict"] = "wrong"
    with pytest.raises(FileExistsError, match="already compared"):
        filled_in(folder, rows)
    assert (folder / COMPARISON_FILE).read_text(encoding="utf-8") == saved


@pytest.mark.parametrize(("part", "change", "message"), [
    ("order", {"verdict": ""}, "row 3: order can't have the verdict ''"),
    ("order", {"verdict": "corect"}, "can't have the verdict 'corect'"),
    ("number", {"verdict": NOTHING}, "number can't have the verdict"),
    ("advice", {"verdict": "wrong"}, "write the advice you found"),
    ("order", {"row": "4"}, "row 3 is missing"),
    ("order", {"row": "4"}, "row 4 is there 2 times"),
    ("order", {"row": "99"}, "row 99: not the row"),
    ("order", {"part": "number"}, "row 3: not the row"),
    ("order", {"run_id": "other"}, "row 3: not the row"),
])
def test_a_blind_row_that_is_not_valid_stops_it(agreed, part, change, message):
    folder, rows = agreed
    of(rows, part).update(change)
    with pytest.raises(ValueError, match=message):
        filled_in(folder, rows)
    assert not (folder / COMPARISON_FILE).exists()


@pytest.mark.parametrize(("change", "message"), [
    ({"run_id": "other"}, "can't be added to the run ID 'other'"),
    ({"part": "order"}, "only judgement and advice can be added"),
    ({"statement": ""}, "needs a statement and the verdict"),
    ({"verdict": NOTHING}, "needs a statement and the verdict"),
    ({"part": "judgement", "statement": "it is too humid"}, "already in the list"),
])
def test_an_added_statement_that_is_not_valid_stops_it(agreed, change, message):
    folder, rows = agreed
    with pytest.raises(ValueError, match=message):
        filled_in(folder, [*rows, added(rows, **change)])


def test_the_same_statement_added_twice_or_a_missing_column_stops_it(agreed):
    folder, rows = agreed
    with pytest.raises(ValueError, match="already in the list"):
        filled_in(folder, [*rows, added(rows), added(rows)])
    (folder / BLIND_CSV).write_text("row;verdict\n1;correct\n", encoding="utf-8")
    with pytest.raises(ValueError, match="must have the columns"):
        compare(folder, folder / "questions.toml")


# The review and the final verdicts: 2 of the 20 runs are blind, 2 others are for the review.


def review(folder, blind_rows):
    """The rows of review.csv after the blind check, filled in with the checker's own verdicts."""
    filled_in(folder, blind_rows)
    write_review(folder, folder / "questions.toml")
    rows = read_csv(folder / REVIEW_CSV)
    assert all(r["reviewer_verdict"] == "" for r in rows)
    for row in rows:
        row["reviewer_verdict"] = row["checker_verdict"] or row["blind_verdict"]
    return rows


def final(folder, rows):
    write_csv(folder / REVIEW_CSV, REVIEW_FIELDS, rows)
    write_final(folder, folder / "questions.toml")
    return read_csv(folder / FINAL_CSV)


def drawn(folder, group):
    return set(ids(json.loads((folder / DRAW_FILE).read_text(encoding="utf-8"))[group]))


def per_part(rows):
    return Counter(r["part"] for r in rows)


def test_what_is_reviewed_after_an_agreed_blind_check(agreed):
    folder, rows = agreed
    listed = review(folder, rows)
    assert not drawn(folder, "blind") & set(ids(listed))
    # 18 runs aren't blind: all their numbers, cannot-answer and wrong buildings (all marked wrong)
    assert per_part(listed) == {"number": 18, "cannot_answer": 9, "wrong_building": 18,
                                "order": 2, "judgement": 4, "advice": 2}
    in_the_draw = {r["run_id"] for r in listed if r["part"] in ("order", "judgement", "advice")}
    assert in_the_draw == drawn(folder, "review")
    shown = of(listed, "judgement")
    assert (shown["section"], shown["checker_verdict"]) == ("secret section", "correct")
    assert of(listed, "number")["note"] == "secret note"


@pytest.mark.parametrize(("part", "expected"), [
    ("judgement", {"number": 18, "cannot_answer": 9, "wrong_building": 18, "order": 2,
                   "judgement": 6, "advice": 2}),  # 4 in the review runs + the 2 disagreed on
    ("order", {"number": 18, "cannot_answer": 9, "wrong_building": 2, "order": 4,
               "judgement": 4, "advice": 2}),  # not the 16 marked wrong outside the drawn runs
])
def test_above_the_limit_only_the_drawn_runs_are_reviewed(agreed, part, expected):
    folder, rows = agreed
    changed = [r for r in rows if r["part"] == part and r["verdict"] == "correct"]
    assert len(changed) == 2  # 2 of 4, or 2 of 7
    for row in changed:
        row["verdict"] = "wrong"
    assert per_part(review(folder, rows)) == expected


def test_what_the_two_disagreed_on_comes_back_with_both_verdicts(agreed):
    folder, rows = agreed
    of(rows, "number")["verdict"] = "correct"
    of(rows, "advice").update(statement="written in the empty row", verdict="correct")
    listed = review(folder, [*rows, added(rows, part="judgement", statement="added below")])
    back = {(r["part"], r["statement"], r["checker_verdict"], r["blind_verdict"])
            for r in listed if r["run_id"] in drawn(folder, "blind")}
    assert back == {("number", "the number 4,4", "wrong", "correct"),
                    ("advice", "written in the empty row", NOTHING, "correct"),
                    ("judgement", "added below", "", "wrong")}


def test_verdicts_changed_after_the_blind_check_stop_the_review(agreed):
    folder, rows = agreed
    filled_in(folder, rows)
    path = folder / VERDICTS_CSV
    path.write_text(path.read_text(encoding="utf-8").replace("too humid", "too dry"),
                    encoding="utf-8")
    with pytest.raises(ValueError, match="has changed since"):
        write_review(folder, folder / "questions.toml")


def test_a_review_file_is_never_written_over(agreed):
    folder, rows = agreed
    review(folder, rows)
    with pytest.raises(FileExistsError, match="your verdicts"):
        write_review(folder, folder / "questions.toml")


def test_the_reviewers_verdict_counts_and_otherwise_the_checkers(agreed):
    folder, rows = agreed
    listed = review(folder, rows)
    changed = of(listed, "judgement")
    changed["reviewer_verdict"] = "wrong"
    result = final(folder, listed)
    assert len(result) == 20 * 6 + 10  # every verdict of every run
    judgement = [r for r in result if r["statement"] == "it is too humid"]
    assert {(r["run_id"], r["checker_verdict"], r["reviewer_verdict"], r["verdict"])
            for r in judgement} == {
        (r["run_id"], "correct",
         # in a blind run the reviewer agreed; outside the draw only the checker has judged
         "wrong" if r["run_id"] == changed["run_id"]
         else "correct" if r["run_id"] in drawn(folder, "blind") | drawn(folder, "review") else "",
         "wrong" if r["run_id"] == changed["run_id"] else "correct") for r in judgement}


def test_the_number_verdicts_are_copied_into_numbers_csv(agreed):
    folder, rows = agreed
    listed = review(folder, rows)
    changed = of(listed, "number")
    changed["reviewer_verdict"] = "correct"
    final(folder, listed)
    numbers = read_csv(folder / NUMBERS_CSV)
    assert len(numbers) == 40
    assert {r["hand_verdict"] for r in numbers if r["number"] == "12"} == {""}
    assert {r["run_id"]: r["hand_verdict"] for r in numbers if r["number"] == "4,4"} == {
        r["run_id"]: "correct" if r["run_id"] == changed["run_id"] else "wrong" for r in numbers}


def test_statements_the_checker_missed_are_in_the_final_verdicts(agreed):
    folder, rows = agreed
    of(rows, "advice").update(statement="in the empty row", verdict="correct")
    listed = review(folder, [*rows, added(rows, statement="kept"),
                             added(rows, statement="given up")])
    next(r for r in listed if r["statement"] == "given up")["reviewer_verdict"] = NOTHING
    next(r for r in listed if r["statement"] == "in the empty row")["reviewer_verdict"] = "correct"
    in_the_draw = next(r for r in listed if r["run_id"] in drawn(folder, "review"))
    result = final(folder, [*listed, {
        **in_the_draw, "row": "", "part": "judgement", "statement": "seen in the review",
        "reviewer_verdict": "wrong"}])
    assert {(r["statement"], r["verdict"]) for r in result} >= {
        ("in the empty row", "correct"), ("kept", "wrong"), ("given up", NOTHING),
        ("seen in the review", "wrong")}
    text = (folder / RESULTS_FILE).read_text(encoding="utf-8")
    assert "changed 0 of" in text
    assert "added 3 statements" in text  # not the one that was given up


def test_the_results_for_each_access_method(agreed):
    folder, rows = agreed
    listed = review(folder, rows)
    for row in listed:
        if (row["part"], row["access"]) == ("cannot_answer", "a"):
            row["reviewer_verdict"] = "wrong"
    of(listed, "wrong_building")["reviewer_verdict"] = "correct"
    changed = sum(r["reviewer_verdict"] != r["checker_verdict"] for r in listed)
    final(folder, listed)
    lines = (folder / RESULTS_FILE).read_text(encoding="utf-8").splitlines()
    table = {tuple(cells[:2]): cells[2:] for line in lines if line.startswith("| ")
             for cells in [line.strip("| ").split(" | ")]}
    blind_a = sum(r["question_id"] == "02" and r["access"] == "a" for r in blind_draw(folder))
    assert table["cannot_answer", "(a)"] == [
        "5", str(blind_a), str(5 - blind_a), f"{20 * blind_a:.1f} %", "5", "5 runs"]
    assert table["cannot_answer", "(b)"] == ["5", "5", "0", "100.0 %", "5", "5 runs"]
    access = of(listed, "wrong_building")["access"]
    assert table["wrong_building", f"({access})"] == ["10", "1", "at least 9", "-", "10", "10 runs"]
    drawn_a = sum(r["access"] == "a" for group in ("blind", "review") for r in json.loads(
        (folder / DRAW_FILE).read_text(encoding="utf-8"))[group])
    assert table["judgement", "(a)"] == ["20", "10", "10", "50.0 %", str(2 * drawn_a), "10 runs"]
    assert table["advice", "(a)"] == ["0", "0", "0", "-", "0", "10 runs"]
    # the listed verdicts and those in the 2 blind runs (6 + 7)
    assert f"changed {changed} of the {len(listed) + 13} verdicts they reviewed" in "\n".join(lines)
    assert "- Disagreement in the blind check, the other checks: 0.0 % of 7" in lines
    assert "Only the drawn runs" not in "\n".join(lines)


def test_above_the_limit_only_the_drawn_runs_count(agreed):
    folder, rows = agreed
    for row in rows:
        if row["statement"] == "it is too humid":
            row["verdict"] = "wrong"
    listed = review(folder, rows)  # the reviewer goes back to the checker's verdict
    outside = next(r for r in listed
                   if r["run_id"] not in drawn(folder, "blind") | drawn(folder, "review"))
    result = final(folder, [*listed, {
        **outside, "row": "", "part": "judgement", "statement": "seen outside the drawn runs",
        "reviewer_verdict": "wrong"}])
    in_the_draw = drawn(folder, "blind") | drawn(folder, "review")
    for row in result:
        counts = row["part"] not in ("judgement", "advice") or row["run_id"] in in_the_draw
        assert bool(row["verdict"]) == counts
    text = (folder / RESULTS_FILE).read_text(encoding="utf-8")
    for access in "ab":
        runs = len({r["run_id"] for r in result
                    if r["run_id"] in in_the_draw and r["access"] == access})
        assert (f"| judgement | ({access}) | {2 * runs} | {runs} | {runs} | 50.0 % | {2 * runs} "
                f"| {runs} drawn runs |") in text
        assert f"| wrong_building | ({access}) | 10 | 0 | at least 10 | - | 10 | 10 runs |" in text
    assert "Only the drawn runs count for judgement and advice, because" in text
    assert "added 0 statements" in text


def test_above_the_limit_the_errors_in_the_drawn_runs_are_all_of_them(agreed):
    folder, rows = agreed
    for row in rows:
        if row["part"] == "order":
            row["verdict"] = "wrong"
    final(folder, review(folder, rows))
    text = (folder / RESULTS_FILE).read_text(encoding="utf-8")
    assert "Only the drawn runs count for wrong_building and order, because" in text
    assert "at least" not in text
    assert "| 0.0 % |" in next(x for x in text.splitlines() if x.startswith("| wrong_building"))
    assert "| 100.0 % |" in next(x for x in text.splitlines() if x.startswith("| order"))


def blind_draw(folder):
    return json.loads((folder / DRAW_FILE).read_text(encoding="utf-8"))["blind"]


def test_nothing_to_check_instead_of_correct_is_not_a_changed_verdict_for_a_whole_run(agreed):
    folder, rows = agreed
    listed = review(folder, rows)
    of(listed, "order")["reviewer_verdict"] = NOTHING
    final(folder, listed)
    assert "changed 0 of" in (folder / RESULTS_FILE).read_text(encoding="utf-8")


def test_an_unfinished_review_stops_it_and_changes_nothing(agreed):
    folder, rows = agreed
    listed = review(folder, rows)
    listed[3]["reviewer_verdict"] = ""
    before = (folder / NUMBERS_CSV).read_bytes()
    with pytest.raises(ValueError, match="row 4: .* can't have the verdict ''"):
        final(folder, listed)
    assert (folder / NUMBERS_CSV).read_bytes() == before
    assert not (folder / FINAL_CSV).exists()
    listed[3]["reviewer_verdict"] = "wrong"
    assert final(folder, listed) == final(folder, listed)  # can be run again
