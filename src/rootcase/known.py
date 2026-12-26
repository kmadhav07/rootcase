"""What an investigator may see: only what could be known at the cutoff."""

import re

from rootcase.case import Case, NotMeasured, UnmeasuredCase

# These notes were true at the cutoff. Any other is withheld: how many records came later,
# how many checkouts the load generator never sent, and every kind that is added one day.
KNOWN_THEN = re.compile(
    r"\d+ checkout requests? had no end yet at the cutoff\."
    r"|The last line was only half written at the cutoff\. It is left out\."
    r"|\d+ of \d+ logs and \d+ of \d+ traces were left out to keep the case small\. "
    r"The metrics and the impact cover all of them\. What is left is a mix of every "
    r"kind of answer, so rare ones look common: read shares from the metrics only\."
)
WITHHELD = NotMeasured(
    status="not_measured",
    reason="Plain code counts the harmed orders after the investigation.",
)


def as_known_at_cutoff(case: Case) -> Case:
    """Take away the impact and all that was made with records from after the cutoff.

    Every method that asks an AI model must use this. The practice cases of version 1 were
    written by hand and have no later records, so they stay as they are.
    """
    manifest = case.manifest
    if manifest.schema_version == 1:
        return case
    known = {
        "known_gaps": [gap for gap in manifest.known_gaps if KNOWN_THEN.fullmatch(gap)],
        # The checksum of the impact changes with what came later.
        "checksums": {
            name: checksum
            for name, checksum in manifest.checksums.items()
            if name != "impact.json"
        },
    }
    return UnmeasuredCase(
        manifest=manifest.model_copy(update=known),
        evidence=case.evidence,
        impact=WITHHELD,
    )
