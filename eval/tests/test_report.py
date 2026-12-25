"""The results tables: the two data-fetching results and the per-run numbers."""

import csv
import json

import pytest

from evaluation.report import build_report, data_fetching, percentile, run_stats, text_numbers


def scored(verdict, hand=""):
    return {"verdict": verdict, "hand_verdict": hand}


def test_the_two_results_have_the_same_base():
    rows = [scored("correct"), scored("correct"), scored("wrong"),
            scored("hand_check", "correct"), scored("left_out"), scored("failed")]
    result = data_fetching(rows)
    assert result["base"] == 4  # left out and failed are not in the base
    assert result["pct_script"] == 50.0  # 2 of 4: the hand check counts as not correct
    assert result["pct_with_hand"] == 75.0  # 3 of 4: the hand verdict counted in


def test_no_result_with_hand_checks_while_a_hand_check_has_no_verdict():
    result = data_fetching([scored("correct"), scored("hand_check")])
    assert result["hand_pending"] == 1
    assert result["pct_script"] == 50.0
    assert result["pct_with_hand"] is None  # would be too low; shown as "-"


def test_a_group_with_only_left_out_runs_has_no_percentage():
    assert data_fetching([scored("left_out")])["pct_script"] is None


def number(verdict, hand="", run_id="r1", access="a"):
    return {"question_id": "01", "access": access, "run_id": run_id, "verdict": verdict,
            "hand_verdict": hand}


def test_numbers_in_the_text_leave_the_skipped_out_of_the_base():
    result = text_numbers([number("found"), number("found"), number("wrong", run_id="r2"),
                           number("hand_check", "correct"), number("skipped"), number("skipped")])
    assert (result["answers"], result["base"], result["skipped"]) == (2, 4, 2)
    assert result["pct_script"] == 50.0  # 2 of 4: the hand check counts as not correct
    assert result["pct_with_hand"] == 75.0  # 3 of 4


def test_a_hand_check_can_also_be_wrong_and_a_missing_one_gives_no_result():
    assert text_numbers([number("found"), number("hand_check", "wrong")])["pct_with_hand"] == 50.0
    result = text_numbers([number("found"), number("hand_check")])
    assert (result["hand_pending"], result["pct_script"]) == (1, 50.0)
    assert result["pct_with_hand"] is None


def test_only_skipped_numbers_give_no_percentage():
    assert text_numbers([number("skipped")])["pct_script"] is None


def test_percentile_by_nearest_rank():
    values = [0.99, 1.29, 1.31, 1.62, 1.94, 2.15, 2.29, 2.45, 2.54, 2.65, 3.26, 3.88, 4.43, 5.17,
              5.80, 7.77, 9.44]  # the dry run's times, n = 17
    assert percentile(values, 0.5) == 2.54  # the middle one
    assert percentile(values, 0.95) == 9.44  # with 17 values, the largest


def test_run_stats():
    logs = [{"totalMs": 1000, "tokens": {"totalTokens": 100}, "costUsd": 0.001},
            {"totalMs": 3000, "tokens": {"totalTokens": 300}, "costUsd": None}]
    stats = run_stats(logs)
    assert stats["time_s"]["mean"] == 2.0
    assert stats["tokens"]["sum"] == 400
    assert stats["cost_usd"]["sum"] == pytest.approx(0.001)  # no cost reported counts as 0


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def test_the_report_keeps_the_access_methods_apart(tmp_path):
    """(a) is right and fast, (b) is wrong and slow; one (b) run failed and has no run ID."""
    def run(run_id, access, error=""):
        return {"round": "1", "question_id": "01", "access": access, "run_id": run_id,
                "log_file": f"{run_id}.json" if run_id else "", "error": error}

    def score(run_id, access, verdict):
        return {"question_id": "01", "access": access, "run_id": run_id, "verdict": verdict,
                "hand_verdict": ""}

    write_csv(tmp_path / "runs.csv", [run("r1", "a"), run("r2", "b"), run("", "b", "HTTP 500")])
    write_csv(tmp_path / "scores.csv", [score("r1", "a", "correct"), score("r2", "b", "wrong"),
                                        score("", "b", "failed")])
    for run_id, ms in (("r1", 1000), ("r2", 9000)):
        (tmp_path / f"{run_id}.json").write_text(json.dumps(
            {"totalMs": ms, "tokens": {"totalTokens": 10}, "costUsd": 0.001,
             "modelError": {"message": "x"} if run_id == "r2" else None}))

    report = build_report(tmp_path)
    assert "Numbers in the text" not in report  # the number check hasn't been run
    write_csv(tmp_path / "numbers.csv", [number("found"), number("skipped"),
                                         number("wrong", run_id="r2", access="b")])
    report = build_report(tmp_path)

    assert "| (a) | 1 | 1 | 1 | 0 | 0 (0) | 1 | 100.0 % | 100.0 % |" in report
    assert "| 01 (b) | 1 | 1 | 0 | 1 | 0 (0) | 0 | 0.0 % | 0.0 % |" in report
    assert "| 01 (a) | 1 | 1 | 1 | 0 | 0 (0) | 0 | 0 | 100.0 % | 100.0 % |" in report
    assert "| 01 (b) | 2 | 1 | 0 | 1 | 0 (0) | 0 | 1 | 0.0 % | 0.0 % |" in report
    assert "could not be read (they count as wrong): (a) 0, (b) 1." in report
    part_a, part_b = report.split("### Access (a), n = 1")[1].split("### Access (b), n = 1")
    assert "| time_s | 1.00 s |" in part_a
    assert "| time_s | 9.00 s |" in part_b
    with (tmp_path / "results_per_question.csv").open(newline="", encoding="utf-8") as file:
        assert [(r["access"], r["correct"]) for r in csv.DictReader(file)] == [("a", "1"),
                                                                               ("b", "0")]
