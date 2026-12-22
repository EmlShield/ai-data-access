"""The results tables: the two data-fetching results and the per-run numbers."""

import pytest

from evaluation.report import data_fetching, percentile, run_stats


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
