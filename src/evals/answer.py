"""Save what the rules say about each case, for evals.score.

uv run python -m evals.answer cases --to answers/practice/rules-m1

It never opens a label.
"""

import argparse
import json
import sys
from pathlib import Path

from rootcase.case import ImpactV2
from rootcase.replay import load_case
from rootcase.rules import investigate


def answer(folder: Path) -> dict:
    case = load_case(folder)
    harmed = None
    if isinstance(case.impact, ImpactV2):
        harmed = [order.order_id for order in case.impact.harmed]
    return {
        "case_id": case.manifest.case_id,
        "answer": investigate(case).model_dump(mode="json"),
        "harmed": harmed,
    }


def main() -> int:
    parser = argparse.ArgumentParser(prog="evals.answer")
    parser.add_argument("cases", type=Path, help="a folder with sealed cases")
    parser.add_argument("--to", type=Path, required=True, metavar="FOLDER")
    options = parser.parse_args()
    try:
        options.to.mkdir(parents=True, exist_ok=True)
        for folder in sorted(options.cases.glob("case-*")):
            text = json.dumps(answer(folder), indent=2) + "\n"
            # "x": what a method once said is never replaced.
            with (options.to / f"{folder.name}.json").open("x") as file:
                file.write(text)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
