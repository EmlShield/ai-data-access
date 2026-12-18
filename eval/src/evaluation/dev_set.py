"""The development question set: the questions and their reference SQL (dev_set/questions.toml).

The file is read only here, so the reference script and the tests read it the same way.
"""

import tomllib
from dataclasses import dataclass
from pathlib import Path

DEV_SET_FILE = Path(__file__).resolve().parents[2] / "dev_set" / "questions.toml"

# The database doesn't have the data the question asks for; the correct answer says so.
CANNOT_ANSWER = "cannot_answer"


@dataclass(frozen=True)
class Question:
    id: str
    customer: int  # the customer asking (simulated login)
    question: str
    tests: str
    reference: dict[str, str]  # query name -> SQL; the results define the correct answer
    expected: str | None = None  # CANNOT_ANSWER, or None when the reference SQL defines the answer

    @property
    def cannot_answer(self) -> bool:
        return self.expected == CANNOT_ANSWER


def load_questions(path: Path = DEV_SET_FILE) -> list[Question]:
    with path.open("rb") as file:
        data = tomllib.load(file)
    return [
        Question(
            id=q["id"],
            customer=q["customer"],
            question=q["question"],
            tests=q["tests"],
            reference={name: sql.strip() for name, sql in q.get("reference", {}).items()},
            expected=q.get("expected"),
        )
        for q in data["question"]
    ]
