"""Add up the saved runs, and write the answers down for evals.score.

uv run python spikes/llm_quota/summary.py docs/m2/quota/runs answers/development-v1

It reads no label. Whether an answer is right is counted by evals.score alone.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

from llm_trial.score import totals

from llm_quota.run import for_the_scorer
from rootcase.replay import load_case

METHODS = ("single", "tools")


def read(folder):
    """Finished runs by case and method, and those that the daily limit stopped."""
    done, stopped = {}, []
    for path in sorted(folder.glob("*.json")):
        record = json.loads(path.read_text())
        if record["totals"] != totals(record["requests"]):
            raise ValueError(f"{path.name}: the totals do not match the requests")
        if "-stopped-" in path.name:
            stopped.append(record)
        else:
            done.setdefault(record["case_id"], {})[record["method"]] = record
    return done, stopped


def middle(numbers):
    ordered = sorted(numbers)
    half = len(ordered) // 2
    return ordered[half] if len(ordered) % 2 else sum(ordered[half - 1 : half + 1]) / 2


def cautious(record):
    """As in M0: what it costs if nothing is cached."""
    return record["totals"]["input"] + record["totals"]["output"]


def describe(records, stopped):
    spent = [record["totals"] for record in records]
    verdicts = [(r["answer"] or {}).get("verdict", "no answer") for r in records]
    return {
        "runs": len(records),
        "requests, middle and most": (
            middle([s["requests"] for s in spent]),
            max(s["requests"] for s in spent),
        ),
        "uncached tokens, middle and most": (
            middle([s["uncached"] for s in spent]),
            max(s["uncached"] for s in spent),
        ),
        "tokens if nothing is cached, middle and most": (
            middle([cautious(r) for r in records]),
            max(cautious(r) for r in records),
        ),
        "model seconds, middle and most": (
            middle([s["api_seconds"] for s in spent]),
            max(s["api_seconds"] for s in spent),
        ),
        "seconds waiting for the limit, middle and most": (
            middle([s["waited_seconds"] for s in spent]),
            max(s["waited_seconds"] for s in spent),
        ),
        "requests refused with 429": sum(s["rate_limited"] for s in spent),
        "garbled tool calls": sum(
            ((q["error"] or {}).get("code") == "tool_use_failed")
            for r in records
            for q in r["requests"]
        ),
        "no valid answer": verdicts.count("no answer"),
        "abstained (insufficient_evidence)": verdicts.count("insufficient_evidence"),
        "stopped by the daily limit": len(stopped),
    }


def main():
    done, stopped = read(Path(sys.argv[1]))
    both = {case: runs for case, runs in done.items() if len(runs) == len(METHODS)}
    for method in METHODS:
        records = [runs[method] for runs in both.values()]
        halted = [record for record in stopped if record["method"] == method]
        print(method)
        for name, value in describe(records, halted).items():
            shown = (
                " and ".join(f"{v:g}" for v in value) if type(value) is tuple else value
            )
            print(f"  {name:<48}{shown}")
    print("both methods together, tokens per case")
    print(f"  {'case':<28}{'uncached':>9}{'if nothing is cached':>22}{'requests':>10}")
    for case, runs in both.items():
        pair = list(runs.values())
        uncached = sum(record["totals"]["uncached"] for record in pair)
        requests = sum(record["totals"]["requests"] for record in pair)
        total = sum(cautious(record) for record in pair)
        print(f"  {case:<28}{uncached:>9}{total:>22}{requests:>10}")
    if len(sys.argv) > 2:
        for method in METHODS:
            folder = Path(sys.argv[2]) / f"llm-{method}"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "asked.txt").write_text("\n".join(both) + "\n")
            for case_id, runs in both.items():
                case = load_case(Path("cases/development-v1") / case_id)
                if answer := for_the_scorer(case, runs[method]):
                    text = json.dumps(answer, indent=2) + "\n"
                    (folder / f"{case_id}.json").write_text(text)


if __name__ == "__main__":
    main()
