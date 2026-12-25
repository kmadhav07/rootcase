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


def main():
    folder = Path(sys.argv[1])
    print(
        "case      method  verdict     cause       bad-ids refs  req 429  input cached"
    )
    print("          output uncached  api_s wait_s")
    per_case = {}
    for path in sorted(folder.glob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        spent = totals(record["requests"])
        assert spent == record["totals"], f"{path.name}: totals do not match"
        label = json.loads(Path(f"labels/{record['case_id']}.json").read_text("utf-8"))
        answer = record["answer"] or {}
        verdict = answer.get("verdict") == label["expected_verdict"]
        named = [cause["id"] for cause in answer.get("causes", [])]
        if label["mechanism"] is None:
            cause = "right" if answer and not named else "WRONG"
        elif label["mechanism"] in named[:1]:
            cause = "right"
        else:  # An unlisted fault has no known ID, so a person reads the text.
            cause = "read it" if named[:1] == ["other"] else "WRONG"
        cited = {item["id"] for item in answer.get("evidence_for", [])}
        wanted = set(label["reference_evidence"])
        print(
            f"{record['case_id']}  {record['method']:<6}  "
            f"{'right' if verdict else 'WRONG':<10}  {cause:<10}  "
            f"{len(record['unknown_evidence_ids']):<7} "
            f"{len(cited & wanted)}/{len(wanted):<3} {spent['requests']:>3} "
            f"{spent['rate_limited']:>3} {spent['input']:>6} {spent['cached']:>6} "
            f"{spent['output']:>6} {spent['uncached']:>8} {spent['api_seconds']:>6} "
            f"{spent['waited_seconds']:>6}"
        )
        both = per_case.setdefault(record["case_id"], [0, 0])
        both[0] += spent["uncached"]
        both[1] += spent["requests"]
    for case_id, (uncached, requests) in per_case.items():
        print(
            f"{case_id} both methods: {uncached} uncached tokens, {requests} requests"
        )


if __name__ == "__main__":
    main()
