"""Compare the detector with the moment at which the trouble really began.

uv run python -m evals.check_detector labels/development cases/development

Misses, false alarms and the delay are three different things and are never added up.
The same files always give the same text.
"""

import argparse
import json
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from evals.development import Recipe
from evals.score import Count
from rootcase.replay import load_case
from rootcase.rules import Window, read_windows


@dataclass
class Case:
    case_id: str
    began: float | None  # Seconds from the start. 0: before it. None: nothing is wrong.
    start: datetime
    windows: list[Window]


@dataclass
class Result:
    missed: Count = field(default_factory=Count)
    false_alarms: Count = field(default_factory=Count)  # On healthy cases.
    early_alarms: Count = field(default_factory=Count)  # Before anything was wrong.
    windows_missed: Count = field(default_factory=Count)
    windows_wrongly_bad: Count = field(default_factory=Count)
    delays: list[float] = field(default_factory=list)
    too_late: int = 0  # Noticed later than at the end of the window it began in.
    lines: list[str] = field(default_factory=list)


def real_beginning(recipe: Recipe) -> float | None:
    if recipe.kind == "healthy":
        return None
    if recipe.lock:
        return recipe.lock.after
    if recipe.kind == "insufficient_evidence":
        return 0  # The fault was there before the recording.
    return recipe.happens_at


def measure(cases: list[Case]) -> Result:
    result = Result()
    for case in cases:
        hurting = [window for window in case.windows if window.hurting]
        if case.began is None:
            result.false_alarms.add(bool(hurting))
            result.windows_wrongly_bad.add(len(hurting), len(case.windows))
            said = "FALSE ALARM" if hurting else "no alarm"
            result.lines.append(f"{case.case_id}  nothing is wrong  {said}")
            continue

        began = case.start + timedelta(seconds=case.began)
        before = [window for window in case.windows if window.end <= began]
        after = [window for window in case.windows if window.begin >= began]
        early = [window for window in before if window.hurting]
        result.early_alarms.add(bool(early))
        result.windows_wrongly_bad.add(len(early), len(before))
        result.windows_missed.add(sum(not w.hurting for w in after), len(after))

        found = next((window for window in hurting if window.end > began), None)
        result.missed.add(found is None)
        when = f"began at {case.began:g} s" if case.began else "began before the start"
        if found is None:
            said = "MISSED"
        elif case.began == 0:
            said = f"noticed at {(found.end - case.start).total_seconds():g} s"
        else:
            delay = (found.end - began).total_seconds()
            result.delays.append(delay)
            result.too_late += found.begin > began
            said = f"noticed after {delay:g} s"
        extra = ", and an EARLY ALARM" if early else ""
        result.lines.append(f"{case.case_id}  {when}  {said}{extra}")
    return result


def render(result: Result) -> str:
    def row(name: str, count: Count) -> str:
        return f"  {name:<52}{count.found:>3} of {count.of}"

    delays = sorted(result.delays)
    lines = [
        "False negatives",
        row("cases with harm that were not noticed", result.missed),
        row("windows with harm that look healthy", result.windows_missed),
        "",
        "False positives",
        row("healthy cases with an alarm", result.false_alarms),
        row("alarms before anything was wrong", result.early_alarms),
        row("windows without harm that look bad", result.windows_wrongly_bad),
        "",
        "Delay, from the real beginning to the end of the first bad window",
    ]
    if delays:
        half = len(delays) // 2
        middle = (
            delays[half] if len(delays) % 2 else sum(delays[half - 1 : half + 1]) / 2
        )
        spread = f"{delays[0]:g} s, {middle:g} s, {delays[-1]:g} s"
        lines += [
            f"  shortest, middle, longest of {len(delays)}: {spread}",
            f"  later than the first possible window: {result.too_late} of {len(delays)}",
        ]
    else:
        lines.append("  no case to measure it")
    return (
        "\n".join([*lines, "", "Each case", *(f"  {x}" for x in result.lines)]) + "\n"
    )


def read_cases(labels: Path, cases: Path) -> list[Case]:
    found = []
    for line in (labels / "attempts.jsonl").read_text().splitlines():
        attempt = json.loads(line)
        if attempt["result"] != "sealed":
            continue
        file = labels / "recipes" / f"{attempt['recipe']:02}.json"
        began = real_beginning(Recipe.model_validate_json(file.read_bytes()))
        case = load_case(cases / attempt["case"])
        start = case.manifest.start
        found.append(Case(attempt["case"], began, start, read_windows(case)))
    return sorted(found, key=lambda case: case.case_id)


def main() -> int:
    parser = argparse.ArgumentParser(prog="evals.check_detector")
    parser.add_argument("labels", type=Path)
    parser.add_argument("cases", type=Path)
    options = parser.parse_args()
    try:
        cases = read_cases(options.labels, options.cases)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(render(measure(cases)), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
