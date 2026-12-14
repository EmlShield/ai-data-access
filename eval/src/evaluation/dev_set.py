"""The development question set: the questions and their reference SQL (dev_set/questions.toml).

The file is read only here, so the reference script and the tests read it the same way.
"""

import tomllib
from dataclasses import dataclass
from pathlib import Path

DEV_SET_FILE = Path(__file__).resolve().parents[2] / "dev_set" / "questions.toml"


@dataclass(frozen=True)
class Question:
    id: str
    customer: int  # the customer asking (simulated login)
    question: str
    tests: str
    reference: dict[str, str]  # query name -> SQL; the results define the correct answer


def load_questions(path: Path = DEV_SET_FILE) -> list[Question]:
    with path.open("rb") as file:
        data = tomllib.load(file)
    return [
        Question(
            id=q["id"],
            customer=q["customer"],
            question=q["question"],
            tests=q["tests"],
            reference={name: sql.strip() for name, sql in q["reference"].items()},
        )
        for q in data["question"]
    ]
