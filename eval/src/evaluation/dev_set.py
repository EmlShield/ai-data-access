"""Question sets: the questions and their reference SQL (the dev set is dev_set/questions.toml).

Question files are read only here, so the reference script, the runner, the scoring and the tests
read them the same way. The unseen set uses the same format but is kept outside the public repo.
"""

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEV_SET_FILE = Path(__file__).resolve().parents[2] / "dev_set" / "questions.toml"

# The database doesn't have the data the question asks for; the correct answer says so.
CANNOT_ANSWER = "cannot_answer"


@dataclass(frozen=True)
class Accept:
    """One accepted way to fetch the answer (ADR-010 Amendment 1): a reference query and the part
    of its result that is the answer. A question can have several (trend levels, other fair
    readings of the question)."""

    query: str  # the name of a reference query
    columns: tuple[str, ...]  # the answer columns; the query's other columns are allowed extras
    # The answer rows. Neither set: all rows. first: the first N rows (a ranking).
    # where: the rows where every column named has the value given (e.g. cannot_trust = true).
    first: int | None = None
    where: dict[str, Any] | None = None


@dataclass(frozen=True)
class Question:
    id: str
    customer: int  # the customer asking (simulated login)
    question: str
    tests: str
    reference: dict[str, str]  # query name -> SQL; the results define the correct answer
    expected: str | None = None  # CANNOT_ANSWER, or None when the reference SQL defines the answer
    accept: tuple[Accept, ...] = ()  # how the fetched data is scored; empty for CANNOT_ANSWER

    @property
    def cannot_answer(self) -> bool:
        return self.expected == CANNOT_ANSWER


@dataclass(frozen=True)
class QuestionSet:
    id: str  # question_set at the top of the file, e.g. "dev"; goes into every run log
    questions: list[Question]


def load_question_set(path: Path = DEV_SET_FILE) -> QuestionSet:
    """Any question file in this format: the dev set, or the unseen set kept outside the repo."""
    with path.open("rb") as file:
        data = tomllib.load(file)
    return QuestionSet(id=data["question_set"], questions=_questions(data))


def load_questions(path: Path = DEV_SET_FILE) -> list[Question]:
    return load_question_set(path).questions


def _questions(data: dict[str, Any]) -> list[Question]:
    return [
        Question(
            id=q["id"],
            customer=q["customer"],
            question=q["question"],
            tests=q["tests"],
            reference={name: sql.strip() for name, sql in q.get("reference", {}).items()},
            expected=q.get("expected"),
            accept=tuple(
                Accept(
                    query=a["query"],
                    columns=tuple(a["columns"]),
                    first=a.get("first"),
                    where=a.get("where"),
                )
                for a in q.get("accept", [])
            ),
        )
        for q in data["question"]
    ]
