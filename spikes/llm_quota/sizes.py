"""Compare the size of the tool outputs of M3 with those the model got in M2.

uv run python spikes/llm_quota/sizes.py cases/development

A record counts as shown if its ID is in one of the outputs. The rules cite records too,
and those are listed: a small output that hides them would be no gain. It opens no label.
"""

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

from llm_trial import tools as old

from llm_quota import run
from rootcase.known import as_known_at_cutoff
from rootcase.replay import load_case
from rootcase.rules import investigate
from rootcase.tools import TOOLS, EvidenceTools

SUMMARIES = [name for name in TOOLS if name != "record"]


def cited_by_the_rules(case):
    diagnosis = investigate(case)
    found = {citation.evidence_id for citation in diagnosis.evidence}
    for cause in diagnosis.causes:
        found |= {c.evidence_id for c in cause.evidence_for + cause.evidence_against}
    return found


def main():
    print("Characters of all summaries together, and records cited by the rules")
    print(
        f"{'case':<28}{'M2':>7}{'M3':>7}{'cited':>7}{'in M2':>7}{'in M3':>7}  cut in M3"
    )
    totals = [0] * 5
    largest = dict.fromkeys(SUMMARIES, 0)
    for folder in sorted(Path(sys.argv[1]).glob("case-*")):
        case = as_known_at_cutoff(load_case(folder))
        before = [run.call(case, name, "{}") for name in old.TOOLS]
        tools = EvidenceTools(case)
        after = {name: tools.call(name, {}) for name in SUMMARIES}
        cited = cited_by_the_rules(case)
        seen = set(re.findall(r"\bev-\d+\b", "\n".join(before)))
        shown = {id_ for output in after.values() for id_ in output.evidence_ids}
        row = [
            sum(map(len, before)),
            sum(len(output.text) for output in after.values()),
            len(cited),
            len(cited & seen),
            len(cited & shown),
        ]
        totals = [a + b for a, b in zip(totals, row, strict=True)]
        for name, output in after.items():
            largest[name] = max(largest[name], len(output.text))
        cut = [name for name, output in after.items() if "[cut: " in output.text]
        numbers = "".join(f"{value:>7}" for value in row)
        print(f"{folder.name:<28}{numbers}  {', '.join(cut) or '-'}")
    print(f"{'all':<28}" + "".join(f"{value:>7}" for value in totals))
    print()
    print("Largest output of each tool in M3:", json.dumps(largest))
    new = [
        {"name": name, "description": tool.description, "parameters": tool.schema}
        for name, tool in TOOLS.items()
    ]
    sizes = [len(json.dumps(definitions)) for definitions in (old.definitions(), new)]
    print(f"List of tools, sent with every request: M2 {sizes[0]}, M3 {sizes[1]}")


if __name__ == "__main__":
    main()
