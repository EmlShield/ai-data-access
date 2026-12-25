"""Results as tables: data fetching, numbers in the text, tokens, time and cost, with access (a) and
(b) kept apart.

Run with (after the scoring and the number check, see README):
    python -m evaluation.report --results <results folder>

Writes results.md (tables) and results_per_question.csv into the results folder. Data fetching is
given as two results (ADR-010 Amendment 1): script only, where a hand check counts as not correct,
and with the hand verdicts filled in. Both use the same base, so the difference between them is
exactly what the hand checks changed. Runs left out (questions the database can't answer) and
failed runs are not in the base; how many there are is shown.

Numbers in the text (ADR-012 Amendment 2) are given the same two ways, counted per number. Skipped
numbers are not data, so they are not in the base; how many there are is shown. Without a
numbers.csv the report has no such part.
"""

import argparse
import csv
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path

from evaluation.runner import RUNS_CSV
from evaluation.scoring import SCORES_CSV
from evaluation.text_numbers import NUMBERS_CSV

NOT_IN_BASE = ("left_out", "failed")


def percentile(values: list[float], share: float) -> float:
    """Nearest rank: the smallest value that at least this share of the values are at or below."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def data_fetching(rows: list[dict[str, str]]) -> dict[str, int | float | None]:
    """The two results for a group of scored runs."""
    base = [r for r in rows if r["verdict"] not in NOT_IN_BASE]
    correct = sum(1 for r in base if r["verdict"] == "correct")
    hand = [r for r in base if r["verdict"] == "hand_check"]
    pending = sum(1 for r in hand if r["hand_verdict"] not in ("correct", "wrong"))
    hand_correct = sum(1 for r in hand if r["hand_verdict"] == "correct")
    return {
        "runs": len(rows),
        "base": len(base),
        "correct": correct,
        "wrong": sum(1 for r in base if r["verdict"] == "wrong"),
        "hand_check": len(hand),
        "hand_pending": pending,
        "left_out": sum(1 for r in rows if r["verdict"] == "left_out"),
        "failed": sum(1 for r in rows if r["verdict"] == "failed"),
        "pct_script": 100 * correct / len(base) if base else None,
        # Only when every hand check has a verdict; otherwise the number would be too low.
        "pct_with_hand": (100 * (correct + hand_correct) / len(base)
                          if base and not pending else None),
    }


def text_numbers(rows: list[dict[str, str]]) -> dict[str, int | float | None]:
    """The two results for a group of checked numbers (rows of numbers.csv)."""
    count = {v: sum(1 for r in rows if r["verdict"] == v)
             for v in ("found", "wrong", "hand_check", "skipped")}
    base = count["found"] + count["wrong"] + count["hand_check"]
    hand = [r["hand_verdict"] for r in rows if r["verdict"] == "hand_check"]
    pending = sum(1 for verdict in hand if verdict not in ("correct", "wrong"))
    return {
        "answers": len({r["run_id"] for r in rows}),
        "base": base,
        **count,
        "hand_pending": pending,
        "pct_script": 100 * count["found"] / base if base else None,
        # As in data_fetching: only when every hand check has a verdict.
        "pct_with_hand": (100 * (count["found"] + hand.count("correct")) / base
                          if base and not pending else None),
    }


def run_stats(logs: list[dict]) -> dict[str, dict[str, float]]:
    """Mean, p50, p95, min, max and sum per run for time, tokens and cost (n = number of logs)."""
    measures = {
        "time_s": [log["totalMs"] / 1000 for log in logs],
        "tokens": [log["tokens"].get("totalTokens") or 0 for log in logs],
        "input_tokens": [log["tokens"].get("inputTokens") or 0 for log in logs],
        "output_tokens": [log["tokens"].get("outputTokens") or 0 for log in logs],
        "cost_usd": [log["costUsd"] or 0 for log in logs],
    }
    return {
        name: {"n": len(values), "mean": statistics.mean(values),
               "p50": percentile(values, 0.5), "p95": percentile(values, 0.95),
               "min": min(values), "max": max(values), "sum": sum(values)}
        for name, values in measures.items() if values
    }


def _pct(value: float | None) -> str:
    return "-" if value is None else f"{value:.1f} %"


def _read(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def build_report(results_dir: Path) -> str:
    scores = _read(results_dir / SCORES_CSV)
    runs = {r["run_id"]: r for r in _read(results_dir / RUNS_CSV) if r["run_id"]}
    logs = defaultdict(list)
    for r in runs.values():
        if r["log_file"] and not r["error"]:  # a failed run is no measurement
            logs[r["access"]].append(
                json.loads((results_dir / r["log_file"]).read_text(encoding="utf-8")))

    by_question = defaultdict(list)
    by_access = defaultdict(list)
    for score in scores:
        by_question[score["question_id"], score["access"]].append(score)
        by_access[score["access"]].append(score)

    lines = [f"# Results: {results_dir.name}", "",
             "Generated by `python -m evaluation.report` from scores.csv, runs.csv and the logs.",
             "", "## Data fetching per access type", ""]
    header = ("| {} | runs | base | correct | wrong | hand check (pending) | left out | failed "
              "| script only | with hand checks |")
    lines += [header.format("access"), "|---" * 10 + "|"]
    for access, rows in sorted(by_access.items()):
        lines.append(_row(f"({access})", data_fetching(rows)))
    lines += ["", "Runs without an answer, because the model wrote a call that could not be read "
              "(they count as wrong): " + ", ".join(
                  f"({access}) {sum(1 for log in access_logs if log.get('modelError'))}"
                  for access, access_logs in sorted(logs.items())) + "."]
    lines += ["", "## Data fetching per question", "", header.format("question"),
              "|---" * 10 + "|"]
    per_question = []
    for (qid, access), rows in sorted(by_question.items()):
        result = data_fetching(rows)
        lines.append(_row(f"{qid} ({access})", result))
        per_question.append({"question_id": qid, "access": access, **result})
    _write_csv(results_dir / "results_per_question.csv", per_question)

    if (results_dir / NUMBERS_CSV).exists():
        lines += _numbers_part(_read(results_dir / NUMBERS_CSV))

    lines += ["", "## Per run", "", "p50/p95 by nearest rank."]
    formats = {"time_s": "{:.2f} s", "tokens": "{:,.0f}", "input_tokens": "{:,.0f}",
               "output_tokens": "{:,.0f}", "cost_usd": "${:.5f}"}
    for access, access_logs in sorted(logs.items()):
        lines += ["", f"### Access ({access}), n = {len(access_logs)}", "",
                  "| | mean | p50 | p95 | min | max | sum |", "|---|---|---|---|---|---|---|"]
        for name, s in run_stats(access_logs).items():
            f = formats[name]
            lines.append(f"| {name} | " + " | ".join(
                f.format(s[k]) for k in ("mean", "p50", "p95", "min", "max", "sum")) + " |")
    return "\n".join(lines) + "\n"


def _numbers_part(numbers: list[dict[str, str]]) -> list[str]:
    """Numbers in the text: one table per access method and one per question."""
    lines = ["", "## Numbers in the text", "",
             "Counted per different number in an answer. It says that a number is in the fetched "
             "data, not that it is on the right building or in the right order."]
    by_access, by_question = defaultdict(list), defaultdict(list)
    for r in numbers:
        by_access[f"({r['access']})"].append(r)
        by_question[f"{r['question_id']} ({r['access']})"].append(r)
    for name, groups in (("access", by_access), ("question", by_question)):
        lines += ["", f"| {name} | answers with numbers | base | found | wrong "
                  "| hand check (pending) | skipped | script only | with hand checks |",
                  "|---" * 9 + "|"]
        for label, rows in sorted(groups.items()):
            n = text_numbers(rows)
            lines.append(f"| {label} | {n['answers']} | {n['base']} | {n['found']} | {n['wrong']} "
                         f"| {n['hand_check']} ({n['hand_pending']}) | {n['skipped']} "
                         f"| {_pct(n['pct_script'])} | {_pct(n['pct_with_hand'])} |")
    return lines


def _row(label: str, r: dict) -> str:
    return (f"| {label} | {r['runs']} | {r['base']} | {r['correct']} | {r['wrong']} "
            f"| {r['hand_check']} ({r['hand_pending']}) | {r['left_out']} | {r['failed']} "
            f"| {_pct(r['pct_script'])} | {_pct(r['pct_with_hand'])} |")


def _write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--results", type=Path, required=True,
                        help="results folder with scores.csv (run the scoring first)")
    args = parser.parse_args()
    report = build_report(args.results.resolve())
    (args.results / "results.md").write_text(report, encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()
