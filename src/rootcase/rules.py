"""Say what happened in a case, or that the evidence is not enough. No LLM, no network.

Every number below was chosen, with its reason, before a fresh capture was judged. Do not
change one to make a result fit.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    Field,
    NonNegativeFloat,
    NonNegativeInt,
    PositiveFloat,
    TypeAdapter,
)

from rootcase.case import Case, StrictModel, Text
from rootcase.replay import check

# A shop that fails one checkout in a hundred needs attention. In a window of 300
# checkouts this ignores one or two unlucky requests.
MAX_FAILED = 0.01
# Orders waits 2 seconds for Payments. At half of that there is still room for a bad day.
MAX_P95_MS = 1000
# A request can be open when a window ends. If they take less than a second, that is at
# most 1 in 15 for the shortest usual window, 15 seconds. More means that they hang.
MIN_ANSWERED = 0.9
# A deployment works at once in this shop, so its fault shows in the next window at the
# latest. A window is 30 seconds long.
MAX_DELAY = timedelta(seconds=30)
# Clocks and windows are rounded.
TOLERANCE = timedelta(seconds=1)


class Citation(StrictModel):
    """One fact, and the record that shows it.

    Direct: the record shows the fault itself. Circumstantial: it only fits in time.
    """

    evidence_id: Text
    fact: Text
    kind: Literal["direct", "circumstantial"]


class Cause(StrictModel):
    name: Literal["provider_timeout", "other"]
    description: Text
    trigger: Text  # The evidence ID of the change that started it.
    evidence_for: list[Citation]
    evidence_against: list[Citation]


class Diagnosis(StrictModel):
    """PLAN.md section 5. `evidence` shows how the shop did, whatever the cause."""

    verdict: Literal["diagnosed", "healthy", "insufficient_evidence"]
    causes: Annotated[list[Cause], Field(max_length=3)]
    evidence: list[Citation]
    missing_checks: list[Text]
    next_step: Text


# --- What the rules read from a payload. Other fields and other records are ignored.


class Span(BaseModel):
    service: str
    name: str
    start_ms: float
    duration_ms: NonNegativeFloat
    status: str | int | None = None


class Trace(BaseModel):
    spans: list[Span]


class Requests(BaseModel, extra="allow"):
    window_s: PositiveFloat
    started: NonNegativeInt
    p95_ms: NonNegativeFloat | None


COUNTS = TypeAdapter(dict[str, NonNegativeInt])


class Change(BaseModel):
    previous: str


@dataclass
class Window:
    """How the checkouts of about 30 seconds went. Metrics cover every request."""

    id: str
    begin: datetime
    end: datetime
    started: int
    answered: int
    failed: int
    p95_ms: float | None

    @property
    def failing(self) -> bool:
        return self.failed > 0 and self.failed >= MAX_FAILED * self.answered

    @property
    def healthy(self) -> bool:
        return (
            self.answered > 0
            and self.answered >= MIN_ANSWERED * self.started
            and not self.failing
            and self.p95_ms is not None
            and self.p95_ms < MAX_P95_MS
        )

    @property
    def summary(self) -> str:
        if self.answered < MIN_ANSWERED * self.started or not self.answered:
            return f"only {self.answered} of {self.started} checkouts were answered."
        speed = "unknown" if self.p95_ms is None else f"{self.p95_ms:g} ms"
        return f"{self.failed} of {self.answered} checkouts failed, p95 {speed}."


@dataclass
class Deployment:
    id: str
    time: datetime
    service: str
    previous: str
    revision: str | None


@dataclass
class Timeout:
    """A request for which Orders gave up on Payments."""

    id: str
    waited_ms: float
    payments_ms: float | None  # None: no answer was recorded.
    reached_payments: datetime | None


def read_windows(case: Case) -> list[Window]:
    windows = []
    for item in case.evidence:
        if (item.source, item.service) != ("metric", "orders"):
            continue
        if item.payload.get("name") != "checkout_requests":
            continue
        requests = check(item.id, Requests.model_validate, item.payload)
        statuses = {
            name.removeprefix("status_"): count
            for name, count in requests.model_extra.items()
            if name.startswith("status_")
        }
        check(item.id, COUNTS.validate_python, statuses)
        windows.append(
            Window(
                id=item.id,
                begin=item.event_time - timedelta(seconds=requests.window_s),
                end=item.event_time,
                started=requests.started,
                answered=sum(statuses.values()),
                failed=sum(n for status, n in statuses.items() if status[0] == "5"),
                p95_ms=requests.p95_ms,
            )
        )
    return sorted(windows, key=lambda window: window.end)


def read_deployments(case: Case) -> list[Deployment]:
    deployments = [
        Deployment(
            item.id,
            item.event_time,
            item.service,
            check(item.id, Change.model_validate, item.payload).previous,
            item.revision,
        )
        for item in case.evidence
        if item.source == "deployment"
    ]
    return sorted(deployments, key=lambda deployment: deployment.time)


def read_timeouts(case: Case) -> Iterator[Timeout]:
    for item in case.evidence:
        if item.source != "trace":
            continue
        spans = check(item.id, Trace.model_validate, item.payload).spans
        by_name = {(span.service, span.name): span for span in spans}
        call = by_name.get(("orders", "call payments"))
        if call is None or call.status != "deadline_exceeded":
            continue
        charge = by_name.get(("payments", "POST /charges"))
        if charge is None:
            yield Timeout(item.id, call.duration_ms, None, None)
        else:
            arrived = item.event_time + timedelta(milliseconds=charge.start_ms)
            yield Timeout(item.id, call.duration_ms, charge.duration_ms, arrived)


# --- The rules


def uncovered(case: Case, windows: list[Window]) -> timedelta:
    """How much of the case has no request metrics."""
    total, covered_until = timedelta(), case.manifest.start
    for window in windows:
        if window.begin - covered_until > TOLERANCE:
            total += window.begin - covered_until
        covered_until = max(covered_until, window.end)
    if case.manifest.cutoff - covered_until > TOLERANCE:
        total += case.manifest.cutoff - covered_until
    return total


def provider_timeout(case: Case, windows: list[Window]) -> Cause | str:
    """Payments answers after Orders gave up, and this began with a Payments deployment.

    Return the cause, or the first of its facts that the evidence does not show.
    """
    timeouts = list(read_timeouts(case))
    if not timeouts:
        return "No trace shows Orders giving up on Payments."

    answered = [timeout for timeout in timeouts if timeout.payments_ms is not None]
    late = [t for t in answered if t.payments_ms > t.waited_ms]
    in_time = [t for t in answered if t.payments_ms <= t.waited_ms]
    if len(late) <= len(in_time):
        return (
            f"Of {len(timeouts)} requests that Orders gave up on, {len(late)} show "
            f"Payments answering too late and {len(in_time)} in time."
        )

    first = min(late, key=lambda timeout: timeout.reached_payments)
    deployments = read_deployments(case)
    earlier = [
        deployment
        for deployment in deployments
        if deployment.service == "payments"
        and deployment.time <= first.reached_payments
    ]
    if not earlier:
        return "No Payments deployment is recorded before the first late answer."
    trigger = earlier[-1]

    before = [window for window in windows if window.end <= trigger.time]
    failing = [window for window in windows if window.failing]
    if not before:
        return f"There are no request metrics from before {trigger.id} to compare with."
    if not failing:
        return "The request metrics do not show failed checkouts."
    onset = failing[0]
    if onset.end <= trigger.time:
        return (
            f"Checkouts already failed before {trigger.id}, so it did not start this."
        )
    if onset.begin > trigger.time + MAX_DELAY:
        return f"Checkouts began to fail more than 30 s after {trigger.id}."

    against = [
        Citation(
            evidence_id=timeout.id,
            fact=f"Orders gave up, but Payments needed only {timeout.payments_ms:g} ms.",
            kind="direct",
        )
        for timeout in in_time[:3]
    ]
    against += [
        Citation(
            evidence_id=other.id,
            fact=f"{other.service} changed to {other.revision} at about the same time. "
            "The timing does not rule it out.",
            kind="circumstantial",
        )
        for other in deployments
        if other is not trigger and before[-1].end < other.time <= onset.end
    ]
    return Cause(
        name="provider_timeout",
        description="Payments answers later than Orders is willing to wait.",
        trigger=trigger.id,
        evidence_for=[
            Citation(
                evidence_id=first.id,
                fact=f"Orders gave up on Payments after {first.waited_ms:g} ms.",
                kind="direct",
            ),
            Citation(
                evidence_id=first.id,
                fact=f"Payments needed {first.payments_ms:g} ms for the same request, "
                "longer than Orders waited.",
                kind="direct",
            ),
            Citation(
                evidence_id=trigger.id,
                fact=f"Payments went from {trigger.previous} to {trigger.revision} "
                "before the first late answer.",
                kind="circumstantial",
            ),
            Citation(
                evidence_id=before[-1].id,
                fact=f"Just before that change, {before[-1].summary}",
                kind="circumstantial",
            ),
            Citation(
                evidence_id=onset.id,
                fact=f"Just after that change, {onset.summary}",
                kind="circumstantial",
            ),
        ],
        evidence_against=against,
    )


def cite(windows: list[Window]) -> list[Citation]:
    return [
        Citation(
            evidence_id=window.id,
            fact=window.summary[0].upper() + window.summary[1:],
            kind="direct",
        )
        for window in windows
    ]


def investigate(case: Case) -> Diagnosis:
    windows = read_windows(case)
    missing = []
    if not windows:
        missing.append("There are no request metrics for Orders.")
    elif hole := uncovered(case, windows):
        seconds = f"{hole.total_seconds():g}"
        missing.append(f"The request metrics do not cover {seconds} s of the window.")

    bad = [window for window in windows if not window.healthy]
    if not missing and not bad:
        return Diagnosis(
            verdict="healthy",
            causes=[],
            evidence=cite(windows),
            missing_checks=[],
            next_step="Nothing to repair in this window.",
        )

    cause = provider_timeout(case, windows)
    if isinstance(cause, Cause):
        return Diagnosis(
            verdict="diagnosed",
            causes=[cause],
            evidence=cite(bad),
            missing_checks=[
                *missing,
                "Which of the changed settings makes Payments slow.",
                "Whether the timeouts end when the change is taken back.",
            ],
            next_step=f"Look at the changes in {cause.trigger} and decide whether to take "
            "them back. This case describes the past: check the shop as it is now first.",
        )
    return Diagnosis(
        verdict="insufficient_evidence",
        causes=[],
        evidence=cite(bad),
        missing_checks=[*missing, cause],
        next_step="Ask a person to investigate. The rules know only provider_timeout.",
    )
