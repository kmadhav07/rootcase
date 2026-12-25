"""Recompute the totals from the saved requests, then compare with the labels.

Only this file reads the labels, and only after the runs are saved.
"""

import json
import sys
from pathlib import Path


def totals(requests):
    """PLAN.md section 6: uncached = input - cached + output."""
    usages = [request["usage"] for request in requests if request["usage"]]
    spent = {
        "requests": len(requests),
        "rate_limited": sum(request["status"] == 429 for request in requests),
        "input": sum(usage["prompt_tokens"] for usage in usages),
        "cached": sum(
            (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
            for usage in usages
        ),
        "output": sum(usage["completion_tokens"] for usage in usages),
    }
    spent["uncached"] = spent["input"] - spent["cached"] + spent["output"]
    spent["api_seconds"] = round(sum(r["latency_s"] for r in requests), 2)
    spent["waited_seconds"] = round(sum(r["waited_s"] for r in requests), 2)
    return spent


def judge(record, label):
    """Return (verdict, cause) as short words for the table."""
    answer = record["answer"]
    if not answer:
        return "no answer", "no answer"
    verdict = "right" if answer["verdict"] == label["expected_verdict"] else "WRONG"
    named = [cause["id"] for cause in answer["causes"]]
    if label["mechanism"] is None:
        return verdict, "WRONG" if named else "none"
    if label["mechanism"] in named[:1]:
        return verdict, "right"
    # An unlisted fault has no known ID, so a person reads the text.
    return verdict, "read it" if named[:1] == ["other"] else "WRONG"


def main():
    columns = [
        "req",
        "garbled",
        "429",
        "input",
        "cached",
        "output",
        "uncached",
        "api_s",
        "wait_s",
    ]
    print(
        f"{'case':<9} {'method':<7} {'verdict':<10} {'cause':<10} {'bad ids':<8}",
        end="",
    )
    print("refs ", *(f"{name:>8}" for name in columns))
    both = {}
    for path in sorted(Path(sys.argv[1]).glob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        case_id, spent = record["case_id"], totals(record["requests"])
        assert spent == record["totals"], f"{path.name}: totals do not match"
        label = json.loads(Path(f"labels/{case_id}.json").read_text(encoding="utf-8"))
        verdict, cause = judge(record, label)
        cited = {
            item["id"] for item in (record["answer"] or {}).get("evidence_for", [])
        }
        wanted = set(label["reference_evidence"])
        numbers = [
            spent["requests"],
            sum(request["status"] == 400 for request in record["requests"]),
            spent["rate_limited"],
            *(spent[name] for name in ("input", "cached", "output", "uncached")),
            spent["api_seconds"],
            spent["waited_seconds"],
        ]
        print(
            f"{case_id:<9} {record['method']:<7} {verdict:<10} {cause:<10} "
            f"{len(record['unknown_evidence_ids']):<8}{len(cited & wanted)}/{len(wanted):<3}",
            *(f"{number:>8}" for number in numbers),
        )
        so_far = both.get(case_id, (0, 0, 0))
        extra = spent["uncached"], spent["input"] + spent["output"], spent["requests"]
        both[case_id] = tuple(a + b for a, b in zip(so_far, extra, strict=True))
    for case_id, (uncached, cautious, requests) in both.items():
        print(
            f"{case_id} both methods: {uncached} uncached tokens, "
            f"{cautious} if nothing were cached, {requests} requests"
        )


if __name__ == "__main__":
    main()
