"""Count how the runs of evals.runs ended, and write their answers down for evals.score.

uv run python -m evals.tally docs/m3/runs --answers answers/development

What the model said and what the guardrails let through are kept and counted apart. Only
the development cases count, and it opens no label. It prints counts and no percentages.
"""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from statistics import median
from typing import Any

from pydantic import ValidationError

from evals.runs import (
    GROUPS,
    METHODS,
    answer_of,
    attempts,
    final,
    interrupted,
    open_runs,
    queue,
)
from rootcase import rules
from rootcase.case import Case
from rootcase.confirm import Confirmation, confirm
from rootcase.guardrails import ClaimedCause
from rootcase.investigator import Investigation, ModelStep
from rootcase.replay import load_case, printable

GROUP = "development"
ENDS = {
    "answered": "answered",
    "refused": "refused by the guardrails",
    "failed": "failed, no answer",
}
MARKS = ("supported", "not confirmed", "not checked", "unreadable")

type Finished = dict[str, dict[str, Investigation]]


def finished(runs: Path) -> Finished:
    """The final run of each case and method."""
    found: Finished = {method: {} for method in METHODS}
    for path, method in queue(GROUP):
        if record := final(runs / GROUP, path.name, method):
            found[method][path.name] = record
    return found


def compared(found: Finished) -> list[str]:
    """Only cases that both methods finished, or one of them would have easier ones."""
    return sorted(set.intersection(*(set(found[method]) for method in METHODS)))


# --- What a model said, and what was let through


def raw(record: Investigation) -> Any:
    """The reply of the model as JSON. Nothing is repaired: None if it is none."""
    try:
        return json.loads(record.raw_answer or "", parse_constant=str)
    except (ValueError, RecursionError):
        return None


def guarded(record: Investigation) -> Any:
    """Never the fallback: that is an answer of the rules."""
    answer = record.checked.answer
    return answer and answer.model_dump(mode="json")


KINDS = {"raw": raw, "guarded": guarded}


def write_answers(runs: Path, answers: Path) -> None:
    found = finished(runs)
    cases = compared(found)
    for method in METHODS:
        for kind, read in KINDS.items():
            folder = answers / f"{method}-{kind}"
            folder.mkdir(parents=True, exist_ok=True)
            for case_id in cases:
                record = found[method][case_id]
                saved = {
                    "case_id": case_id,
                    "outcome": record.outcome,
                    "problem": record.checked.problem,
                    "answer": read(record),
                    "harmed": record.harmed,  # From plain code, not from the model.
                }
                if kind == "raw":
                    saved["raw"] = record.raw_answer
                keep(folder / f"{case_id}.json", json.dumps(saved, indent=1) + "\n")
    (answers / "asked.txt").write_text("".join(f"{case_id}\n" for case_id in cases))


def keep(file: Path, text: str) -> None:
    """An answer never changes. If it does, somebody must look."""
    if not file.exists():
        file.write_text(text, encoding="utf-8")
    elif file.read_text(encoding="utf-8") != text:
        raise ValueError(f"{file} is not what the record says")


def marks(case: Case, answer: Any) -> list[Confirmation | None]:
    """What the records say about each cause. None: the cause cannot be read."""
    causes = answer.get("causes") if isinstance(answer, dict) else None
    found: list[Confirmation | None] = []
    for cause in causes if isinstance(causes, list) else []:
        try:
            found.append(confirm(case, ClaimedCause.model_validate(cause)))
        except ValidationError:
            found.append(None)
    return found


def by_the_rules(case: Case) -> dict[str, Any]:
    """In the form in which a model answers."""
    answer = rules.investigate(case).model_dump(mode="json")
    for cause in answer["causes"]:
        for side in ("evidence_for", "evidence_against"):
            cause[side] = [
                {name: item[name] for name in ("evidence_id", "kind")}
                for item in cause[side]
            ]
    return answer


# --- What it took


def usage(record: Investigation) -> dict[str, int]:
    steps = [step for step in record.steps if isinstance(step, ModelStep)]
    cached = 0
    for step in steps:
        body = answer_of(step).get("body")
        used = body.get("usage") if isinstance(body, dict) else None
        details = (used or {}).get("prompt_tokens_details") or {}
        cached += details.get("cached_tokens") or 0
    tokens_in = sum(step.tokens_in or 0 for step in steps)
    tokens_out = sum(step.tokens_out or 0 for step in steps)
    return {
        "requests": len(steps),
        "busy": sum(answer_of(step).get("status") == 429 for step in steps),
        "unknown": sum(step.tokens_in is None for step in steps),
        "input": tokens_in,
        "cached": cached,
        "output": tokens_out,
        "uncached": tokens_in - cached + tokens_out,
        "at most": int(record.used.get("tokens", 0)),
    }


def seconds(record: Investigation) -> tuple[float, float]:
    """The model at work, and the whole run with all its waiting."""
    steps = [step for step in record.steps if isinstance(step, ModelStep)]
    work = sum(s.seconds - (answer_of(s).get("waited_s") or 0) for s in steps)
    whole = record.used.get("seconds", 0) + (steps[-1].seconds if steps else 0)
    return work, whole


# --- The text


def table(title: str, columns: list[str], rows: dict[str, list[Any]]) -> list[str]:
    width = max(len(name) for name in [title, *rows]) + 2
    cells = [*columns, *(str(cell) for row in rows.values() for cell in row)]
    wide = max(12, *(len(cell) + 2 for cell in cells))
    return [
        title.ljust(width) + "".join(column.rjust(wide) for column in columns),
        *(
            name.ljust(width) + "".join(str(cell).rjust(wide) for cell in row)
            for name, row in rows.items()
        ),
        "",
    ]


def spread(numbers: list[float], digits: int = 0) -> str:
    """The middle and the most."""
    if not numbers:
        return "-"
    return " / ".join(f"{n:,.{digits}f}" for n in (median(numbers), max(numbers)))


def how_they_ended(found: Finished) -> list[str]:
    records = [list(found[method].values()) for method in METHODS]
    used = [[usage(record) for record in column] for column in records]
    time = [[seconds(record) for record in column] for column in records]

    def total(name: str) -> list[str]:
        return [f"{sum(use[name] for use in column):,}" for column in used]

    rows: dict[str, list[Any]] = {"finished runs": [len(column) for column in records]}
    for outcome, name in ENDS.items():
        rows[name] = [sum(r.outcome == outcome for r in column) for column in records]
    rows |= {
        "shown the rules' answer instead": [
            sum(record.fallback is not None for record in column) for column in records
        ],
        "requests": total("requests"),
        "refused by the minute limit": total("busy"),
        "replies without a token count": total("unknown"),
        "input tokens": total("input"),
        "of these cached": total("cached"),
        "output tokens": total("output"),
        "uncached tokens": total("uncached"),
        "uncached, middle and most": [
            spread([use["uncached"] for use in column]) for column in used
        ],
        "model seconds, middle and most": [
            spread([work for work, _ in column], 1) for column in time
        ],
        "whole run in seconds, middle and most": [
            spread([whole for _, whole in column]) for column in time
        ],
    }
    return table("All finished runs", list(METHODS), rows)


def what_they_said(found: Finished) -> list[str]:
    cases = compared(found)
    columns = ["rules"] + [f"{how} {kind}" for how in METHODS for kind in KINDS]
    verdicts = {column: Counter() for column in columns}
    causes = {column: Counter() for column in columns}

    def add(column: str, answer: Any, said: list[Confirmation | None]) -> None:
        verdict = answer.get("verdict") if isinstance(answer, dict) else None
        verdicts[column][verdict if isinstance(verdict, str) else None] += 1
        causes[column]["all"] += len(said)
        for mark in said:
            causes[column][mark.mark if mark else "unreadable"] += 1
            partial = mark and mark.mark == "supported" and mark.citations == "partial"
            causes[column]["partial"] += bool(partial)

    for case_id in cases:
        case = load_case(GROUPS[GROUP] / case_id)
        answer = by_the_rules(case)
        add("rules", answer, marks(case, answer))
        for method in METHODS:
            record = found[method][case_id]
            add(f"{method} raw", raw(record), marks(case, raw(record)))
            add(f"{method} guarded", guarded(record), record.support)

    rows = {
        f"verdict {name}": [verdicts[column][name] for column in columns]
        for name in ("diagnosed", "healthy", "insufficient_evidence")
    }
    known = [sum(row) for row in zip(*rows.values(), strict=True)]
    rows["no verdict"] = [len(cases) - count for count in known]
    rows["causes named"] = [causes[column]["all"] for column in columns]
    for mark in MARKS:
        rows[f"causes {mark}"] = [causes[column][mark] for column in columns]
    rows["supported with partial citations"] = [
        causes[column]["partial"] for column in columns
    ]
    return table(f"The {len(cases)} cases of both", columns, rows)


def cost_of_a_case(found: Finished) -> list[str]:
    """For the quota table of the plan. The highest case decides."""
    sums = []
    for case_id in compared(found):
        used = [usage(found[method][case_id]) for method in METHODS]
        sums.append(
            [
                sum(use["uncached"] for use in used),
                sum(use["input"] + use["output"] for use in used),
                sum(use["at most"] for use in used),
            ]
        )
    if not sums:
        return []
    most = [f"{max(column):,}" for column in zip(*sums, strict=True)]
    return [
        "Highest case, both methods together",
        f"  uncached tokens: {most[0]}",
        f"  if nothing is cached: {most[1]}",
        f"  as the guardrails count, unknown replies in full: {most[2]}",
        "",
    ]


def every_run(runs: Path) -> list[str]:
    lines = ["Every attempt"]
    for path, method in queue(GROUP):
        for number, record in enumerate(attempts(runs / GROUP, path.name, method), 1):
            why = interrupted(record)
            end = f"interrupted, kept: {why}" if why else record.outcome
            problem = "" if why else printable(record.checked.problem or "")
            used = usage(record)
            lines.append(
                f"  {path.name} {method} {number}: {end}, {used['requests']} requests, "
                f"{used['uncached']:,} uncached{problem and f'. {problem}'}"
            )
    waiting = open_runs(runs / GROUP, queue(GROUP))
    lines += [f"  {path.name} {method}: not run yet" for path, method in waiting]
    return lines


def summary(runs: Path) -> str:
    found = finished(runs)
    lines = [*how_they_ended(found), *what_they_said(found), *cost_of_a_case(found)]
    return "\n".join([*lines, *every_run(runs)]) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(prog="evals.tally")
    parser.add_argument("runs", type=Path, help="a folder that evals.runs made")
    parser.add_argument("--answers", type=Path, metavar="FOLDER")
    options = parser.parse_args()
    try:
        if options.answers:
            write_answers(options.runs, options.answers)
        print(summary(options.runs), end="")
    except (OSError, ValueError) as error:
        print(f"error: {printable(str(error))}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
