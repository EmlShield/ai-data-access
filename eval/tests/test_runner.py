"""The evaluation runner, with a fake AI layer: no tokens, no server, no database."""

import csv
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from evaluation.dev_set import Question, QuestionSet
from evaluation.runner import AskResult, http_ask, run_evaluation

QUESTIONS = QuestionSet(id="test", questions=[
    Question(id="01", customer=2, question="Hvor mange sensorer?", tests="", reference={}),
    Question(id="02", customer=6, question="Hvilke bygninger?", tests="", reference={}),
])


class FakeAiLayer:
    """Answers like POST /ask and writes a run log the way the AI layer names it."""

    def __init__(self, runs_dir, fail=(), always_uses=None):
        self.runs_dir, self.fail, self.asked = runs_dir, set(fail), []
        self.always_uses = always_uses  # an access method, whatever was asked for
        self.access = []

    def __call__(self, question, question_set_id, access):
        self.asked.append((question.id, question_set_id))
        self.access.append(access)
        if question.id in self.fail:
            return AskResult(error="HTTP 500: provider down")
        run_id = f"run-{len(self.asked)}"
        log = {"ids": {"runId": run_id, "questionId": question.id},
               "model": {"accessMethod": self.always_uses or access}}
        (self.runs_dir / f"2026-12-22T10-00-00-000Z_{run_id}.json").write_text(json.dumps(log))
        return AskResult(run_id=run_id)


def read_csv(out_dir):
    with (out_dir / "runs.csv").open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def run(tmp_path, ai, rounds=1, access="a", **kwargs):
    return run_evaluation(QUESTIONS, rounds=rounds, access=access, ask=ai, out_dir=tmp_path / "out",
                          runs_dir=tmp_path / "runs", log=lambda _: None, **kwargs)


@pytest.fixture
def runs_dir(tmp_path):
    (tmp_path / "runs").mkdir()
    return tmp_path / "runs"


def test_one_round_asks_every_question_once_and_saves_the_logs(tmp_path, runs_dir):
    ai = FakeAiLayer(runs_dir)
    run(tmp_path, ai)
    assert ai.asked == [("01", "test"), ("02", "test")]
    rows = read_csv(tmp_path / "out")
    assert [(r["round"], r["question_id"], r["customer_id"], r["error"]) for r in rows] == [
        ("1", "01", "2", ""), ("1", "02", "6", "")]
    for row in rows:  # the raw log is copied into the results folder, next to runs.csv
        log = json.loads((tmp_path / "out" / row["log_file"]).read_text())
        assert log["ids"]["runId"] == row["run_id"]


def test_rounds_go_through_the_whole_set_each_time(tmp_path, runs_dir):
    ai = FakeAiLayer(runs_dir)
    run(tmp_path, ai, rounds=2)
    assert [q for q, _ in ai.asked] == ["01", "02", "01", "02"]
    assert [r["round"] for r in read_csv(tmp_path / "out")] == ["1", "1", "2", "2"]


def test_a_failed_run_is_recorded_and_the_rest_still_run(tmp_path, runs_dir):
    run(tmp_path, FakeAiLayer(runs_dir, fail={"01"}))
    rows = read_csv(tmp_path / "out")
    assert rows[0]["error"] == "HTTP 500: provider down"
    assert rows[0]["log_file"] == ""
    assert rows[1]["error"] == ""


def test_started_again_it_skips_runs_that_went_well_and_retries_failed_ones(tmp_path, runs_dir):
    run(tmp_path, FakeAiLayer(runs_dir, fail={"01"}))
    again = FakeAiLayer(runs_dir)
    run(tmp_path, again, rounds=2)
    # Round 1: only the failed 01 again. Round 2: both.
    assert [q for q, _ in again.asked] == ["01", "01", "02"]
    assert len(read_csv(tmp_path / "out")) == 5  # 2 from the first start + 3 new; one header


def test_a_run_log_that_cant_be_found_is_an_error(tmp_path, runs_dir):
    def ask_without_log(question, question_set_id, access):
        return AskResult(run_id="no-such-run")

    run(tmp_path, ask_without_log)
    assert all("expected one run log" in r["error"] for r in read_csv(tmp_path / "out"))


def test_both_access_methods_can_share_a_results_folder(tmp_path, runs_dir):
    ai = FakeAiLayer(runs_dir)
    run(tmp_path, ai, access="a")
    run(tmp_path, ai, access="b")
    run(tmp_path, ai, access="b")  # started again: everything is done, nothing is asked
    assert ai.access == ["a", "a", "b", "b"]
    assert [(r["question_id"], r["access"], r["error"]) for r in read_csv(tmp_path / "out")] == [
        ("01", "a", ""), ("02", "a", ""), ("01", "b", ""), ("02", "b", "")]


def test_a_run_that_used_another_access_method_is_an_error(tmp_path, runs_dir):
    run(tmp_path, FakeAiLayer(runs_dir, always_uses="a"), access="b")
    assert [r["error"] for r in read_csv(tmp_path / "out")] == [
        "asked for access (b), the run log says (a)"] * 2


def test_an_unknown_access_method_is_refused(tmp_path, runs_dir):
    ai = FakeAiLayer(runs_dir)
    with pytest.raises(ValueError, match=r"\(c\)"):
        run(tmp_path, ai, access="c")
    assert ai.asked == []


def test_http_ask_sends_what_the_readme_describes():
    """POST /ask with question, customerId (a JSON number), the question IDs and access."""
    received = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802 (the name http.server calls)
            received["path"] = self.path
            received["body"] = json.loads(self.rfile.read(int(self.headers["content-length"])))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"answer": "...", "runId": "abc"}).encode())

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.handle_request, daemon=True).start()
    try:
        result = http_ask(f"http://127.0.0.1:{server.server_port}")(
            QUESTIONS.questions[0], "test", "b")
    finally:
        server.server_close()
    assert result == AskResult(run_id="abc")
    assert received["path"] == "/ask"
    assert received["body"] == {"question": "Hvor mange sensorer?", "customerId": 2,
                                "questionId": "01", "questionSetId": "test", "access": "b"}


def test_http_ask_reports_an_ai_layer_that_isnt_running():
    result = http_ask("http://127.0.0.1:9", timeout_s=2)(QUESTIONS.questions[0], "test", "a")
    assert result.run_id is None
    assert "no answer from the AI layer" in result.error
