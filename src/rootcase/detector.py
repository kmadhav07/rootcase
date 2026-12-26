"""Say if customers are being hurt, and since when. It names no cause.

It looks at the same windows of request metrics as the rules, with the same limits. A
window is known when it ends, so that is the earliest moment for an alarm.
"""

from typing import Literal

from pydantic import AwareDatetime

from rootcase.case import Case, StrictModel, Text
from rootcase.rules import Citation, cite, missing_metrics, read_windows


class Detection(StrictModel):
    status: Literal["harm", "no_harm", "unknown"]
    began_after: AwareDatetime | None  # The window in which it began, and its end.
    noticed_at: AwareDatetime | None
    evidence: list[Citation]
    missing_checks: list[Text]


def detect(case: Case) -> Detection:
    windows = read_windows(case)
    missing = missing_metrics(case, windows)
    missing += [
        f"{window.id} shows no answered checkout, so it says nothing."
        for window in windows
        if not window.healthy and not window.hurting
    ]
    first = next((n for n, window in enumerate(windows) if window.hurting), None)
    if first is None:
        return Detection(
            status="unknown" if missing else "no_harm",
            began_after=None,
            noticed_at=None,
            evidence=cite(windows),
            missing_checks=missing,
        )
    if first == 0:
        missing.append(
            "The first window already shows harm. It may have begun before the recording."
        )
    return Detection(
        status="harm",
        began_after=windows[first].begin,
        noticed_at=windows[first].end,
        evidence=cite(windows[max(0, first - 1) : first + 1]),
        missing_checks=missing,
    )
