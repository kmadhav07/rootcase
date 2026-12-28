"""Run both AI methods once on each sealed case, and keep every attempt.

uv run python -m evals.runs freeze docs/m3/runs
uv run --env-file .env python -m evals.runs run docs/m3/runs

First everything that can change a result is written down and committed. The second
command goes on where the last one ended. What a model said is never a reason to ask it
again. Of a label it reads only the checksum.
"""

import argparse
import fcntl
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from evals.score import KNOWN, NAMES
from rootcase import groq, investigator
from rootcase.guardrails import Limits, definitions
from rootcase.investigator import Investigation, ModelStep, investigate, save_to
from rootcase.replay import load_case, printable

METHODS = ("single", "loop")
# The demo is only shown. It comes last, and nothing counts it: see evals.tally.
GROUPS = {"development": Path("cases/development"), "demo": Path("cases/demo")}
LABELS = Path("labels/development")
DONE = "every run is done"
AGAIN = (
    "A run is made again only if it has no answer because the free quota of the day "
    "ended, Groq could not be reached or had an error of its own (5xx), or the program "
    "was stopped. Both attempts are kept. Every other run is final."
)

type Queue = list[tuple[Path, str]]


# --- What is fixed before the first run


def checksum(*files: Path) -> str:
    total = hashlib.sha256()
    for file in sorted(files):
        total.update(f"{file.name} {file.stat().st_size}\n".encode())
        total.update(file.read_bytes())
    return total.hexdigest()


def queue(group: str) -> Queue:
    """Both methods on one case before the next, so an early end compares the same."""
    folders = sorted(GROUPS[group].glob("case-*"))
    return [(folder, method) for folder in folders for method in METHODS]


def setup() -> dict[str, Any]:
    code = [*Path("src/rootcase").rglob("*.py"), *Path("src/evals").glob("*.py")]
    parts = {
        "provider": {
            "url": groq.URL,
            "model": groq.MODEL.model_dump(),
            "settings": groq.SETTINGS,
            "limits_of_the_free_plan": groq.FREE_LIMITS,
        },
        "prompts": {
            "instructions": investigator.INSTRUCTIONS,
            "json_only": investigator.JSON_ONLY,
            "answer_now": investigator.ANSWER_NOW,
            "unreadable": investigator.UNREADABLE,
            "try_again": investigator.TRY_AGAIN,
        },
        "tools": definitions(),
        "limits": Limits().model_dump(),
        "order": {
            group: [f"{folder.name} {method}" for folder, method in queue(group)]
            for group in GROUPS
        },
        "cases": {
            group: {
                folder.name: checksum(*folder.iterdir())
                for folder in sorted(where.glob("case-*"))
            }
            for group, where in GROUPS.items()
        },
        "labels": {
            file.stem: checksum(file) for file in sorted(LABELS.glob("case-*.json"))
        },
        "scoring": {"counts": NAMES, "known_faults": sorted(KNOWN), "again": AGAIN},
        "code": {str(path): checksum(path) for path in sorted(code)},
        "packages": checksum(Path("uv.lock")),
    }
    return json.loads(json.dumps(parts))


def freeze(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "frozen.json").open("x", encoding="utf-8") as file:
        file.write(json.dumps(setup(), indent=1) + "\n")


def check_frozen(folder: Path) -> None:
    frozen, now = json.loads((folder / "frozen.json").read_text()), setup()
    parts = sorted(frozen.keys() | now.keys())
    if changed := [part for part in parts if frozen.get(part) != now.get(part)]:
        raise ValueError(f"changed since it was frozen: {', '.join(changed)}")


def check_committed(file: Path) -> None:
    saved = subprocess.run(
        ["git", "show", f"HEAD:./{file.name}"],
        cwd=file.parent,
        check=False,
        capture_output=True,
    )
    if saved.returncode or saved.stdout != file.read_bytes():
        raise ValueError(f"{file.name} is not committed as it is")


# --- Running


def answer_of(step: ModelStep) -> dict[str, Any]:
    """What Groq sent back in this step: status, limits, waited_s and body."""
    return step.received if isinstance(step.received, dict) else {}


def interrupted(record: Investigation) -> str | None:
    """Why this attempt may be made again. None: it is final, whatever it says."""
    if record.outcome == "unfinished":
        return "the program was stopped"
    steps = [step for step in record.steps if isinstance(step, ModelStep)]
    if not steps:
        return None
    last = steps[-1]
    broken = last.problem and (answer_of(last).get("status") or 0) >= 500
    if broken or last.problem in (groq.DAILY_LIMIT, groq.NO_REPLY):
        return last.problem
    return None


def attempts(folder: Path, case_id: str, method: str) -> list[Investigation]:
    """All of them, the first one first."""
    found = []
    for file in sorted(folder.glob(f"{case_id}-{method}-*.json")):
        try:
            found.append(Investigation.model_validate_json(file.read_bytes()))
        except ValueError as error:
            raise ValueError(f"{file.name} cannot be read: {error}") from None
    return found


def final(folder: Path, case_id: str, method: str) -> Investigation | None:
    tries = attempts(folder, case_id, method)
    return next((record for record in tries if not interrupted(record)), None)


def open_runs(folder: Path, queue: Queue) -> Queue:
    return [(path, how) for path, how in queue if not final(folder, path.name, how)]


def requests_left(record: Investigation) -> int | None:
    """What Groq said last about this day."""
    left = None
    for step in record.steps:
        if isinstance(step, ModelStep):
            limits = answer_of(step).get("limits") or {}
            left = limits.get("x-ratelimit-remaining-requests") or left
    return None if left is None else int(left)


def run_all(
    folder: Path, queue: Queue, provider: investigator.Provider, **options: Any
) -> str:
    """Make every run that is still open. Returns why it ended."""
    folder.mkdir(parents=True, exist_ok=True)
    lock = os.open(folder, os.O_RDONLY)
    left = None
    try:
        # Two programs at once would ask twice for the same case.
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for path, method in open_runs(folder, queue):
            if left is not None and left < Limits().requests:
                return f"stopped: only {left} requests are left today"
            number = len(attempts(folder, path.name, method)) + 1
            file = folder / f"{path.name}-{method}-{number}.json"
            record = investigate(
                load_case(path), provider, method, save=save_to(file), **options
            )
            problem = record.checked.problem or ""
            print(file.stem, record.outcome, printable(problem), flush=True)
            if reason := interrupted(record):
                return f"stopped: {reason}"
            left = requests_left(record)
    finally:
        os.close(lock)
    return DONE


def run(folder: Path) -> None:
    check_committed(folder / "frozen.json")
    check_frozen(folder)
    key = os.environ.get("GROQ_API_KEY")
    if not key:
        raise ValueError("GROQ_API_KEY is not set")
    provider = groq.Groq(key)
    for group in GROUPS:
        end = run_all(folder / group, queue(group), provider)
        if end != DONE:
            break
    print(end)
    for group in GROUPS:
        for path, method in open_runs(folder / group, queue(group)):
            print(f"not run yet: {group} {path.name} {method}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="evals.runs")
    parser.add_argument("step", choices=("freeze", "run"))
    parser.add_argument("folder", type=Path, help="where the runs are kept")
    options = parser.parse_args(argv)
    try:
        {"freeze": freeze, "run": run}[options.step](options.folder)
    except (OSError, ValueError) as error:
        print(f"error: {printable(str(error))}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
