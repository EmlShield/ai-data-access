"""The evaluation runner: asks the AI layer every question in a set, round by round (ADR-008).

Run with (the AI layer running with npm start, see README):
    python -m evaluation.runner --rounds 1 --out <results folder> [--access b]
        [--questions <question file>]

Each run goes to the AI layer's POST /ask, from the outside, like any other client. The AI layer
writes the run log; the runner copies it into the results folder and adds a line to runs.csv, so
the raw data is saved before anything is scored. Started again with the same results folder, it
skips the runs that went well and continues: a round that has started is always finished
(ADR-008). Both access methods can use the same results folder.
"""

import argparse
import csv
import json
import shutil
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from evaluation.dev_set import DEV_SET_FILE, Question, QuestionSet, load_question_set

DEFAULT_URL = "http://localhost:3000"
# The AI layer writes its run logs here (README: runs/ at the top of the code repo, or RUNS_DIR).
DEFAULT_RUNS_DIR = Path(__file__).resolve().parents[3] / "runs"
RUNS_CSV = "runs.csv"
FIELDS = ["round", "question_set", "question_id", "customer_id", "access", "run_id", "log_file",
          "error"]
# How the model reaches the database: (a) the AI layer's own run_sql tool, (b) its MCP server.
ACCESS_METHODS = ("a", "b")


@dataclass(frozen=True)
class AskResult:
    run_id: str | None = None
    error: str | None = None  # why the run failed; the runner records it and moves on


# Sends one question (question, question set ID, access method) to the AI layer. Passed in, so the
# tests can use a fake (no tokens, no server).
Ask = Callable[[Question, str, str], AskResult]


def http_ask(url: str, timeout_s: float = 180) -> Ask:
    """POST /ask, as in the README. Returns the run ID, or the error the AI layer gave."""

    def ask(question: Question, question_set_id: str, access: str) -> AskResult:
        body = json.dumps({
            "question": question.question,
            "customerId": question.customer,
            "questionId": question.id,
            "questionSetId": question_set_id,
            "access": access,
        }).encode("utf-8")
        request = urllib.request.Request(
            f"{url}/ask", data=body, headers={"content-type": "application/json"}, method="POST"
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout_s) as response:
                return AskResult(run_id=json.loads(response.read())["runId"])
        except urllib.error.HTTPError as error:
            return AskResult(error=f"HTTP {error.code}: {error.read().decode('utf-8', 'replace')}")
        except (urllib.error.URLError, TimeoutError) as error:
            return AskResult(error=f"no answer from the AI layer at {url}: {error}")

    return ask


def find_run_log(runs_dir: Path, run_id: str) -> Path:
    """The AI layer names each log <start time>_<run ID>.json."""
    matches = list(runs_dir.glob(f"*_{run_id}.json"))
    if len(matches) != 1:
        raise FileNotFoundError(
            f"expected one run log for {run_id} in {runs_dir}, found {len(matches)}"
        )
    return matches[0]


def wrong_access(run_log: Path, access: str) -> str | None:
    """An error if the AI layer used another access method than the one that was asked for."""
    used = json.loads(run_log.read_text(encoding="utf-8")).get("model", {}).get("accessMethod")
    return None if used == access else f"asked for access ({access}), the run log says ({used})"


def done_runs(out_dir: Path) -> set[tuple[int, str, str]]:
    """(round, question ID, access) of the runs in runs.csv that went well in an earlier start."""
    path = out_dir / RUNS_CSV
    if not path.exists():
        return set()
    with path.open(newline="", encoding="utf-8") as file:
        return {(int(row["round"]), row["question_id"], row["access"])
                for row in csv.DictReader(file) if not row["error"]}


def run_evaluation(question_set: QuestionSet, *, rounds: int, access: str, ask: Ask,
                   out_dir: Path, runs_dir: Path, pause_s: float = 0,
                   log: Callable[[str], None] = print) -> list[dict[str, str]]:
    """Asks every question once per round, in the file's order; returns the new runs.csv rows."""
    if access not in ACCESS_METHODS:
        raise ValueError(f"access method ({access}) doesn't exist; use a or b")
    if rounds < 1:
        raise ValueError("rounds must be 1 or more")

    logs_dir = out_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / RUNS_CSV
    new_file = not csv_path.exists()
    done = done_runs(out_dir)
    new_rows = []

    with csv_path.open("a", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS)
        if new_file:
            writer.writeheader()
        for round_no in range(1, rounds + 1):
            for question in question_set.questions:
                if (round_no, question.id, access) in done:
                    continue
                result = ask(question, question_set.id, access)
                log_file, error = "", result.error or ""
                if result.run_id:
                    try:
                        source = find_run_log(runs_dir, result.run_id)
                        shutil.copy2(source, logs_dir / source.name)
                        log_file = f"logs/{source.name}"
                        error = wrong_access(source, access) or ""
                    except FileNotFoundError as missing:
                        error = str(missing)
                row = {
                    "round": str(round_no), "question_set": question_set.id,
                    "question_id": question.id, "customer_id": str(question.customer),
                    "access": access, "run_id": result.run_id or "", "log_file": log_file,
                    "error": error,
                }
                writer.writerow(row)
                file.flush()  # each run is saved at once, so a stop loses nothing
                new_rows.append(row)
                status = f"FAILED: {error}" if error else "ok"
                log(f"round {round_no} - {question.id} - access ({access}) - {status}")
                if pause_s:
                    time.sleep(pause_s)
    return new_rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--questions", type=Path, default=DEV_SET_FILE,
                        help="question file (default: the dev set)")
    parser.add_argument("--rounds", type=int, required=True, help="runs per question")
    parser.add_argument("--out", type=Path, required=True,
                        help="results folder: runs.csv and copies of the run logs")
    parser.add_argument("--access", default="a", choices=ACCESS_METHODS,
                        help="a: the AI layer's own tool (default), b: its MCP server")
    parser.add_argument("--url", default=DEFAULT_URL, help=f"the AI layer (default {DEFAULT_URL})")
    parser.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR,
                        help="where the AI layer writes its run logs (its RUNS_DIR)")
    parser.add_argument("--pause", type=float, default=0, help="seconds between runs")
    args = parser.parse_args()

    rows = run_evaluation(
        load_question_set(args.questions.resolve()), rounds=args.rounds, access=args.access,
        ask=http_ask(args.url), out_dir=args.out.resolve(), runs_dir=args.runs_dir.resolve(),
        pause_s=args.pause,
    )
    failed = sum(1 for row in rows if row["error"])
    print(f"{len(rows)} runs, {failed} failed. Saved in {args.out / RUNS_CSV}")
    if failed:
        print("Start it again with the same --out to retry the failed runs.")


if __name__ == "__main__":
    main()
