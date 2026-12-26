"""What an investigator may see: only what could be known at the cutoff."""

import re

from rootcase.case import Case, CaseV2, NotMeasured, UnmeasuredCase

# These notes were true at the cutoff. Any other is withheld: how many records came later,
# how many checkouts the load generator never sent, and every kind that is added one day.
KNOWN_THEN = re.compile(
    r"\d+ checkout requests? had no end yet at the cutoff\."
    r"|The last line was only half written at the cutoff\. It is left out\."
    r"|\d+ of \d+ logs and \d+ of \d+ traces were left out to keep the case small\. .*"
)
WITHHELD = NotMeasured(
    status="not_measured",
    reason="Plain code counts the harmed orders after the investigation.",
)


def as_known_at_cutoff(case: Case) -> Case:
    """Take away the impact and the notes that needed records from after the cutoff.

    Every method that asks an AI model must use this. The practice cases of version 1 were
    written by hand and have no later records, so they stay as they are.
    """
    if not isinstance(case, CaseV2):
        return case
    gaps = [gap for gap in case.manifest.known_gaps if KNOWN_THEN.fullmatch(gap)]
    manifest = case.manifest.model_copy(update={"known_gaps": gaps})
    return UnmeasuredCase(manifest=manifest, evidence=case.evidence, impact=WITHHELD)
