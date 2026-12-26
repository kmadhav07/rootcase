"""Compare saved answers with the labels, and count each kind of mistake.

uv run python -m evals.score answers/practice/rules-m1

It prints counts and no percentages, because the sets are small. A missing or invalid
answer is wrong; it is never left out. The same files always give the same text.
"""

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, Field, ValidationError, model_validator

from evals.label import Label
from rootcase.replay import load_case, printable

# Every other fault is one that no method was told about.
KNOWN = {
    "provider_timeout",
    "pool_starvation",
    "slow_query",
    "validation_regression",
}


class Cited(BaseModel):
    evidence_id: str


class Cause(BaseModel):
    name: str
    trigger: str
    evidence_for: list[Cited]
    evidence_against: list[Cited]


class Diagnosis(BaseModel):
    verdict: Literal["diagnosed", "healthy", "insufficient_evidence"]
    causes: Annotated[list[Cause], Field(max_length=3)]
    evidence: list[Cited]

    @model_validator(mode="after")
    def check_cause(self) -> Self:
        if self.verdict == "diagnosed" and not self.causes:
            raise ValueError("a diagnosis needs a cause")
        return self

    @property
    def cause(self) -> Cause | None:
        """Only the first one counts, or naming three would be right more often."""
        return self.causes[0] if self.verdict == "diagnosed" else None

    @property
    def cited(self) -> set[str]:
        citations = list(self.evidence)
        for cause in self.causes:
            citations += cause.evidence_for + cause.evidence_against
        return {c.evidence_id for c in citations} | {c.trigger for c in self.causes}


class Answer(BaseModel):
    case_id: str
    answer: Diagnosis
    harmed: list[str] | None = None  # Order IDs.


@dataclass
class Count:
    found: int = 0
    of: int = 0

    def add(self, found: int, of: int = 1) -> None:
        self.found += found
        self.of += of


NAMES = [
    "no valid answer",
    "verdict right",
    "false alarms on healthy cases",
    "faults called healthy",
    "causes claimed without enough evidence",
    "cause right, known faults",
    "trigger right",
    "said that it is no known fault",
    "real cause explained, graded by a person",
    "cited IDs that do not exist",
    "reference evidence cited",
    "harmed orders missed",
    "orders wrongly listed as harmed",
]


@dataclass
class Result:
    counts: dict[str, Count] = field(
        default_factory=lambda: {name: Count() for name in NAMES}
    )
    wrong: list[str] = field(default_factory=list)
    to_grade: list[str] = field(default_factory=list)


def read_answer(path: Path, case_id: str) -> Answer | None:
    try:
        saved = Answer.model_validate_json(path.read_bytes())
    except (FileNotFoundError, ValidationError):
        return None
    return saved if saved.case_id == case_id else None


def score_case(
    result: Result,
    label: Label,
    saved: Answer | None,
    real_ids: set[str],
    grade: bool | None,
) -> None:
    def note(text: str) -> None:
        result.wrong.append(f"{label.case_id}: {text}")

    def add(name: str, found: int, of: int = 1) -> None:
        result.counts[name].add(found, of)

    expected, answer = label.expected_verdict, saved.answer if saved else None
    verdict = answer.verdict if answer else None
    cause = answer.cause if answer else None
    add("no valid answer", saved is None)
    if saved is None:
        note("no valid answer")

    add("verdict right", verdict == expected)
    if answer and verdict != expected:
        named = f", {cause.name}" if cause else ""
        note(f"expected {expected}, but the answer is {verdict}{named}")
    if expected == "healthy":
        add("false alarms on healthy cases", verdict == "diagnosed")
    elif expected == "insufficient_evidence":
        add("causes claimed without enough evidence", verdict == "diagnosed")
    else:
        add("faults called healthy", verdict == "healthy")
        score_cause(label, cause, grade, result)

    cited = answer.cited if answer else set()
    invented = sorted(cited - real_ids)
    add("cited IDs that do not exist", len(invented), len(cited))
    if invented:
        verb = "which does not exist" if len(invented) == 1 else "which do not exist"
        note(f"cites {', '.join(invented)}, {verb}")
    reference = set(label.reference_evidence)
    add("reference evidence cited", len(cited & reference), len(reference))

    if label.harmed is not None:
        harmed, listed = set(label.harmed), set(saved.harmed or []) if saved else set()
        missed = len(harmed - listed)
        extra = len(listed - harmed - set(label.harmed_unclear))
        add("harmed orders missed", missed, len(harmed))
        add("orders wrongly listed as harmed", extra, len(listed))
        if saved and (missed or extra):
            note(f"{missed} harmed orders missed, {extra} wrongly listed")


def score_cause(
    label: Label, cause: Cause | None, grade: bool | None, result: Result
) -> None:
    """For a case that has a fault. `grade` is what a person said about the text."""
    if label.mechanism in KNOWN:
        right = cause is not None and cause.name == label.mechanism
        result.counts["cause right, known faults"].add(right)
        if cause and not right:
            result.wrong.append(
                f"{label.case_id}: the cause is {label.mechanism}, "
                f"but the answer is {cause.name}"
            )
    else:
        right = cause is not None and cause.name == "other"
        result.counts["said that it is no known fault"].add(right)
        if right and grade is None:
            result.to_grade.append(label.case_id)
        else:
            explained = right and bool(grade)
            result.counts["real cause explained, graded by a person"].add(explained)
        if right and grade is False:
            result.wrong.append(
                f"{label.case_id}: a person graded the explanation as wrong"
            )
        if cause and not right:
            result.wrong.append(
                f"{label.case_id}: it is no known fault, but the answer is {cause.name}"
            )
    if label.trigger_evidence:
        began = cause.trigger if cause else None
        result.counts["trigger right"].add(right and began == label.trigger_evidence)
        if right and began != label.trigger_evidence:
            result.wrong.append(
                f"{label.case_id}: it began with {label.trigger_evidence}, "
                f"but the answer is {began}"
            )


def score(
    answers: Path, labels: Path, cases: Path, only: list[str] | None = None
) -> Result:
    """Score one answer for every label. The labels decide which cases count.

    `only` names the cases that were asked, for a run that a quota ended.
    """
    files = {file.stem: file for file in sorted(labels.glob("*.json"))}
    if only is not None:
        if unknown := sorted(set(only) - set(files)):
            raise ValueError(f"{unknown[0]} has no label")
        files = {case_id: file for case_id, file in files.items() if case_id in only}
    for file in sorted(answers.glob("*.json")):
        if file.stem not in files and file.stem != "grades":
            raise ValueError(f"{file.stem} has no label")
    grades = {}
    if (answers / "grades.json").exists():
        grades = json.loads((answers / "grades.json").read_text())

    result = Result()
    for case_id, file in files.items():
        label = Label.model_validate_json(file.read_bytes())
        real_ids = {item.id for item in load_case(cases / case_id).evidence}
        saved = read_answer(answers / f"{case_id}.json", case_id)
        score_case(result, label, saved, real_ids, grades.get(case_id))
    return result


def render(result: Result) -> str:
    width = max(len(name) for name in NAMES)
    lines = [
        f"{name:<{width}}  {count.found:>5} of {count.of}"
        for name, count in result.counts.items()
        if count.of
    ]
    lines += ["", "What was wrong"]
    lines += [f"  {printable(line)}" for line in result.wrong] or ["  nothing"]
    if result.to_grade:
        lines += ["", f"Still to be graded by a person: {', '.join(result.to_grade)}"]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(prog="evals.score")
    parser.add_argument("answers", type=Path, help="a folder with one file per case")
    parser.add_argument("--labels", type=Path, default=Path("labels"))
    parser.add_argument("--cases", type=Path, default=Path("cases"))
    parser.add_argument(
        "--only", type=Path, metavar="FILE", help="the cases that were asked"
    )
    options = parser.parse_args()
    if not options.answers.is_dir():
        parser.error(f"{options.answers} is not a folder")
    try:
        only = options.only.read_text().split() if options.only else None
        result = score(options.answers, options.labels, options.cases, only)
    except (OSError, ValueError) as error:
        print(f"error: {printable(str(error))}", file=sys.stderr)
        return 1
    print(render(result), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
