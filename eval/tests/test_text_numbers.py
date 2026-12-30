"""The number check (ADR-012 Amendment 2), with small made-up run logs."""

import csv
import json

import pytest

from evaluation.text_numbers import check_answer, check_results

ROW = {"building_id": 25, "unit": "8. th", "avg_mould": "6.1811723054808742", "avg_co2": "434.9",
       "readings": "14545", "last_data_at": "2026-11-10T02:00:00.000Z", "diff": "-0.2"}


def make_log(answer, rows=(ROW,), question="Hvordan har mine 3 bygninger det?", context=(),
             sql="SELECT 1 FROM reading WHERE measured_at >= '2026-09-01'"):
    return {
        "logVersion": "5", "ids": {"customerId": 6}, "question": question, "answer": answer,
        "answerNumbers": [{"number": n, "inContext": True} for n in context],
        "attempts": [{"attempt": 1, "sql": sql, "outcome": "rows",
                      "result": {"ok": True, "columns": list(rows[0]), "rows": list(rows)}}],
    }


def verdicts(answer, **kwargs):
    return {e["number"]: e["verdict"] for e in check_answer(make_log(answer, **kwargs))}


@pytest.mark.parametrize(("answer", "expected"), [
    # found: rounded to the decimals the text uses, with a comma or a dot
    ("Bygning 25 har 6,2 %", {"25": "found", "6,2": "found"}),
    ("**6.18 %**", {"6.18": "found"}),
    ("6,3 %", {"6,3": "hand_check"}),
    # a whole number for a value that isn't whole
    ("435 ppm", {"435": "wrong"}),
    ("ca. 435 ppm", {"435": "found"}),
    ("næsten **435** ppm", {"435": "found"}),
    ("omkring 434 ppm", {"434": "found"}),  # either side
    ("cirka 436 ppm", {"436": "hand_check"}),
    ("435 ppm, altså ca. 435", {"435": "found"}),  # once, with the best verdict
    # thousands
    ("14 545 målinger", {"14 545": "found"}),
    ("14\u202f545 målinger", {"14 545": "found"}),
    ("14.545 målinger", {"14.545": "found"}),
    ("14.546 målinger", {"14.546": "hand_check"}),
    # calculated or made up
    ("næsten 12 gange højere", {"12": "hand_check"}),
    ("0,2 lavere", {"0,2": "found"}),  # -0.2 in the rows
    # names with a number in them
    ("Lejlighed 8. th er værst", {"8. th": "found"}),
    ("Lejlighed 9. th er værst", {"9": "hand_check"}),
    # not data: the question, list numbering, a digit in a word
    ("Dine 3 bygninger", {"3": "skipped"}),
    ("1. Bygning 25\n2) CO2 og CO₂\n| **3.** | **Bygning 25** |", {"25": "found"}),
    ("tre dage", {}),
    # the customer asking: 6 is close to 6.18 in the rows, but it isn't a rounded value
    ("alle data for kunde 6", {"6": "skipped"}),
    ("dine bygninger (`customer_id = 6`)", {"6": "skipped"}),
    ("dit kundenummer (6)", {"6": "skipped"}),
    ("kunde 7", {"7": "wrong"}),  # another customer's number gets no special treatment
    ("risikoen er 6 %", {"6": "wrong"}),
])
def test_numbers(answer, expected):
    assert verdicts(answer) == expected


@pytest.mark.parametrize(("answer", "value", "expected"), [
    # with decimals: cut off or rounded (ADR-012 Amendment 3)
    ("36,808", "36.8088646023072253", "found"),
    ("36,809", "36.8088646023072253", "found"),
    ("0,254", "0.25454461378902598668", "found"),
    ("36,807", "36.8088646023072253", "hand_check"),
    ("36,810", "36.8088646023072253", "hand_check"),
    ("0,2 lavere", "-0.29", "found"),  # the sign is left out before the cut
    # whole numbers keep the old rule
    ("434", "434.9", "wrong"),
    ("435", "434.9", "wrong"),
])
def test_a_number_with_decimals_may_be_cut_off(answer, value, expected):
    assert list(verdicts(answer, rows=({"v": value},)).values()) == [expected]


@pytest.mark.parametrize(("answer", "expected"), [
    # a limit for 1.8 (ADR-012 Amendment 3)
    ("under 2 %", {"2": "hand_check"}),
    ("**Under** **2 %**", {"2": "hand_check"}),
    ("mere end 1 %", {"1": "hand_check"}),
    ("mindre enn 2 %", {"2": "hand_check"}),  # Norwegian
    ("højst 2 %", {"2": "hand_check"}),
    ("maks. 2 %", {"2": "hand_check"}),
    ("≤ 2 %", {"2": "hand_check"}),
    # not a limit
    ("2 %", {"2": "wrong"}),
    ("lav<br>2 %", {"2": "wrong"}),
    ("under hele perioden 2 %", {"2": "wrong"}),  # the word has to be right before the number
    ("2 %, altså under 2 %", {"2": "wrong"}),  # the first one is a mistake on its own
    ("under 2 %, altså 2 %", {"2": "wrong"}),
    # only "wrong" changes
    ("under 1,8 %", {"1,8": "found"}),
    ("under ca. 2 %", {"2": "found"}),
])
def test_a_limit_goes_to_hand_check_instead_of_wrong(answer, expected):
    assert verdicts(answer, rows=({"v": "1.8"},)) == expected


def test_the_reason_says_that_the_number_was_cut_off():
    entry, = check_answer(make_log("36,808 %", rows=({"v": "36.8088"},)))
    assert entry["reason"] == "36.8088 in the rows, cut off"


@pytest.mark.parametrize(("answer", "expected"), [
    # in the rows
    ("Sidst set 2026‑11‑10 02:00", {"2026-11-10 02:00": "found"}),
    ("Sidst set 10. november 2026 kl. 02:00", {"10. november 2026 kl. 02:00": "found"}),
    ("Sidst set 11. november 2026", {"11. november 2026": "hand_check"}),
    ("Sidst set 2026-11-10 03:00", {"2026-11-10 03:00": "hand_check"}),
    # the period: in the SQL, or the dataset's "now"
    ("fra 1. september 2026 til 30. november 2026",
     {"1. september 2026": "skipped", "30. november 2026": "skipped"}),
    ("September 2026", {"September 2026": "skipped"}),
    ("01.09. – 30.11. 2026", {"01.09.": "skipped", "30.11. 2026": "skipped"}),
    # two dates with only a dash between them (from the dry run, 25 Dec)
    ("2026‑09‑01 00:00–2026‑11‑30 23:00",
     {"2026-09-01 00:00": "skipped", "2026-11-30 23:00": "skipped"}),
    ("før 30 nov‑2026", {"30 nov-2026": "skipped"}),
    ("2026-09-01 05:00", {"2026-09-01 05:00": "hand_check"}),  # the SQL says midnight
    ("(01.09–30.11 2026)", {"01.09": "skipped", "30.11 2026": "skipped"}),
    ("mellem 22.91 og 23.05", {"22.91": "hand_check", "23.05": "hand_check"}),  # not dates
    ("Risikoen er 6.2. Den falder.", {"6.2": "found"}),  # the end of a sentence, not 6 February
])
def test_dates(answer, expected):
    assert verdicts(answer) == expected


def test_digits_in_a_reference_to_a_context_file_are_not_numbers():
    text = ("6,2 % <quote homes/2021-a.md KEY FINDINGS> og <section b7.md TLDR sha256:4f2a99> "
            "men 77 dage")
    assert verdicts(text) == {"6,2": "found", "77": "hand_check"}


def test_rows_come_before_the_context_files():
    # 25 is in both. 60 is only in the context: skipped, although it may be used wrong (known gap).
    assert verdicts("Bygning 25 har 60 %", context=("25", "60")) == {"25": "found", "60": "skipped"}
    assert verdicts("Bygning 25 har 60 %") == {"25": "found", "60": "hand_check"}


def test_a_guide_value_is_skipped_also_when_a_row_is_close_to_it():
    assert verdicts("under 24 °C", rows=({"t": "23.6"},), context=("24",)) == {"24": "skipped"}


def test_only_rows_the_model_saw_count():
    rows = [{"n": i} for i in range(100, 160)]  # the model saw the first 50: 100-149
    assert verdicts("149 og 150", rows=rows) == {"149": "found", "150": "hand_check"}


def test_a_log_without_the_context_numbers_is_refused():
    log = make_log("6,2 %")
    del log["answerNumbers"]
    with pytest.raises(ValueError, match="version 5 or newer"):
        check_answer(log)


def test_results_folder_keeps_the_hand_verdicts(tmp_path):
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "r1.json").write_text(json.dumps(make_log("6,2 % er 12 gange mere")),
                                               encoding="utf-8")
    header = "round,question_set,question_id,customer_id,access,run_id,log_file,error\n"
    (tmp_path / "runs.csv").write_text(
        header + "1,dev,01,2,a,r1,logs/r1.json,\n1,dev,02,6,a,,,HTTP 500\n", encoding="utf-8")

    check_results(tmp_path)
    path = tmp_path / "numbers.csv"
    text = path.read_text(encoding="utf-8")
    assert text.count("\n") == 3  # the header and two numbers; the failed run has no answer
    path.write_text("\n".join(line + "correct" if "hand_check" in line else line
                              for line in text.splitlines()) + "\n", encoding="utf-8")

    check_results(tmp_path)
    with path.open(newline="", encoding="utf-8") as file:
        rows = {row["number"]: row for row in csv.DictReader(file)}
    assert rows["12"]["hand_verdict"] == "correct"
    assert rows["6,2"]["hand_verdict"] == ""
    assert "12 gange mere" in rows["12"]["in_the_text"]
