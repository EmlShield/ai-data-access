"""Loading any question file: the dev set, the unseen set or another one in the same format."""

from evaluation.dev_set import DEV_SET_FILE, UNSEEN_SET_FILE, load_question_set
from evaluation.reference import RESULTS_FILE, results_file

# A made-up question file in the same format.
OTHER_SET = '''
question_set = "other"

[[question]]
id = "01"
customer = 4
question = "Hvor mange bygninger har jeg?"
tests = "made up for the test"

[question.reference]
main = "SELECT count(*) AS buildings FROM building WHERE customer_id = 4"

[[question.accept]]
query = "main"
columns = ["buildings"]

[[question]]
id = "02"
customer = 4
question = "Hvad koster min varme?"
tests = "made up for the test"
expected = "cannot_answer"
'''


def test_the_dev_set_has_its_own_id():
    assert load_question_set().id == "dev"


def test_the_unseen_set_has_its_own_id():
    assert load_question_set(UNSEEN_SET_FILE).id == "unseen"


def test_another_question_file_loads_with_its_own_id(tmp_path):
    path = tmp_path / "questions.toml"
    path.write_text(OTHER_SET, encoding="utf-8")
    question_set = load_question_set(path)
    assert question_set.id == "other"
    assert [q.id for q in question_set.questions] == ["01", "02"]
    assert question_set.questions[0].accept[0].columns == ("buildings",)
    assert question_set.questions[1].cannot_answer


def test_reference_results_are_saved_next_to_the_question_file(tmp_path):
    assert results_file(DEV_SET_FILE) == RESULTS_FILE
    assert results_file(tmp_path / "questions.toml") == tmp_path / "reference_results.json"
