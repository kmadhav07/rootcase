"""Say what happened in a case, or that the evidence is not enough. No LLM, no network.

Every number below has its reason beside it. All but LONG_WORK_MS were chosen before a
fresh capture was judged. Do not change one to make a result fit.
"""

from collections.abc import Callable, Iterator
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

from rootcase.case import Case, Evidence, StrictModel, Text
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
# A whole healthy checkout takes about 30 ms. Work of half a second inside one step uses
# half of what MAX_P95_MS allows for everything. Chosen when the development cases were
# known: see docs/m2/rules.md for what other limits would do.
LONG_WORK_MS = 500
# Clocks and windows are rounded.
TOLERANCE = timedelta(seconds=1)


class Citation(StrictModel):
    """One fact, and the record that shows it.

    Direct: the record shows the fault itself. Circumstantial: it only fits in time.
    """

    evidence_id: Text
    fact: Text
    kind: Literal["direct", "circumstantial"]


CauseName = Literal[
    "provider_timeout",
    "pool_starvation",
    "slow_query",
    "validation_regression",
    "other",
]


class Cause(StrictModel):
    name: CauseName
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
    waited_ms: NonNegativeFloat = 0  # For a database connection, before the work.
    error: str | None = None

    @property
    def end_ms(self) -> float:
        return self.start_ms + self.duration_ms


class Trace(BaseModel):
    spans: list[Span]


class Requests(BaseModel, extra="allow"):
    window_s: PositiveFloat
    started: NonNegativeInt
    p95_ms: NonNegativeFloat | None


COUNTS = TypeAdapter(dict[str, NonNegativeInt])


class NoConnection(BaseModel):
    pool_size: NonNegativeInt
    pool_available: NonNegativeInt
    requests_waiting: NonNegativeInt


class Refusal(BaseModel):
    rule: str
    currency: str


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
    refused: int  # The shop did not accept the checkout. A declined card is no refusal.
    p95_ms: float | None

    @property
    def failing(self) -> bool:
        return self.failed > 0 and self.failed >= MAX_FAILED * self.answered

    @property
    def refusing(self) -> bool:
        return self.refused > 0 and self.refused >= MAX_FAILED * self.answered

    @property
    def slow(self) -> bool:
        return self.p95_ms is not None and self.p95_ms >= MAX_P95_MS

    @property
    def hanging(self) -> bool:
        return self.answered < MIN_ANSWERED * self.started

    @property
    def hurting(self) -> bool:
        return self.failing or self.refusing or self.slow or self.hanging

    @property
    def healthy(self) -> bool:
        """Not the opposite of hurting: a window can also say nothing."""
        return self.answered > 0 and self.p95_ms is not None and not self.hurting

    @property
    def summary(self) -> str:
        if self.hanging or not self.answered:
            return f"only {self.answered} of {self.started} checkouts were answered."
        speed = "unknown" if self.p95_ms is None else f"{self.p95_ms:g} ms"
        refused = f", {self.refused} were refused" if self.refused else ""
        return (
            f"{self.failed} of {self.answered} checkouts failed{refused}, p95 {speed}."
        )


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
                refused=sum(
                    n
                    for status, n in statuses.items()
                    if status[0] == "4" and status != "402"
                ),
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


@dataclass
class DatabaseStep:
    """One use of a database connection, seen in a trace."""

    id: str
    time: datetime
    service: str
    revision: str | None
    name: str
    waited_ms: float
    other: Span | None  # The longest work inside it that is not the database's.
    work_ms: float  # Without the wait and without that other work.
    ended_well: bool


def read_database_steps(case: Case) -> Iterator[DatabaseStep]:
    for item in case.evidence:
        if item.source != "trace":
            continue
        spans = check(item.id, Trace.model_validate, item.payload).spans
        for step in spans:
            if not step.name.startswith("db: "):
                continue
            inside = [
                span
                for span in spans
                if span.service == step.service
                # Never the request itself: it lasts at least as long as each step.
                and span.duration_ms < step.duration_ms
                and not span.name.startswith("db: ")
                and span.start_ms >= step.start_ms
                and span.end_ms <= step.end_ms + 2  # Each time is rounded.
            ]
            other = max(inside, key=lambda span: span.duration_ms, default=None)
            work = step.duration_ms - step.waited_ms
            yield DatabaseStep(
                id=item.id,
                time=item.event_time + timedelta(milliseconds=step.start_ms),
                service=step.service,
                revision=item.revision,
                name=step.name,
                waited_ms=step.waited_ms,
                other=other,
                work_ms=max(0, work - (other.duration_ms if other else 0)),
                ended_well=step.error is None,
            )


def logs(case: Case, service: str, message: str) -> list[Evidence]:
    found = [
        item
        for item in case.evidence
        if (item.source, item.service) == ("log", service)
        and item.payload.get("message") == message
    ]
    return sorted(found, key=lambda item: item.event_time)


# --- What shows a cause itself. rootcase.confirm asks the same questions.


def late_answers(case: Case) -> tuple[list[Timeout], list[Timeout]]:
    """The requests that Orders gave up on: Payments answered too late, or in time."""
    answered = [t for t in read_timeouts(case) if t.payments_ms is not None]
    late = [t for t in answered if t.payments_ms > t.waited_ms]
    return late, [t for t in answered if t.payments_ms <= t.waited_ms]


def slow_statements(case: Case) -> list[DatabaseStep]:
    return [
        step
        for step in read_database_steps(case)
        if step.service == "orders" and step.ended_well and step.work_ms >= LONG_WORK_MS
    ]


def kept_connections(case: Case) -> list[DatabaseStep]:
    """A connection that is kept during other work."""
    return [
        step
        for step in read_database_steps(case)
        if step.service == "orders"
        and step.ended_well  # Otherwise it may never have had a connection.
        and step.other
        and step.other.duration_ms >= LONG_WORK_MS
        and step.other.duration_ms > step.work_ms
    ]


def empty_pools(case: Case) -> list[tuple[Evidence, NoConnection]]:
    return [
        (item, usage)
        for item in logs(case, "orders", "database unavailable")
        if (usage := check(item.id, NoConnection.model_validate, item.payload))
        and usage.pool_available == 0
    ]


def refusals(case: Case) -> list[Evidence]:
    return logs(case, "orders", "checkout refused")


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


@dataclass
class Blame:
    """A deployment that fits in time, and the windows just before and after it."""

    trigger: Deployment
    before: Window
    onset: Window
    others: list[Deployment]  # They fit in time too.

    def evidence_for(self, first: str) -> list[Citation]:
        trigger = self.trigger
        return [
            Citation(
                evidence_id=trigger.id,
                fact=f"{trigger.service.capitalize()} went from {trigger.previous} to "
                f"{trigger.revision} before the first {first}.",
                kind="circumstantial",
            ),
            Citation(
                evidence_id=self.before.id,
                fact=f"Just before that change, {self.before.summary}",
                kind="circumstantial",
            ),
            Citation(
                evidence_id=self.onset.id,
                fact=f"Just after that change, {self.onset.summary}",
                kind="circumstantial",
            ),
        ]

    def evidence_against(self) -> list[Citation]:
        return [
            Citation(
                evidence_id=other.id,
                fact=f"{other.service} changed to {other.revision} at about the same "
                "time. The timing does not rule it out.",
                kind="circumstantial",
            )
            for other in self.others
        ]


def blame(
    case: Case,
    windows: list[Window],
    service: str,
    seen_at: datetime,
    what: str,
    is_bad: Callable[[Window], bool],
    failed: str = "failed",
    fail: str = "fail",
) -> Blame | str:
    """Find the deployment of this service that began it, or say which fact is missing.

    `seen_at` is when `what` was first seen. `is_bad` says whether a window shows it.
    """
    deployments = read_deployments(case)
    earlier = [d for d in deployments if d.service == service and d.time <= seen_at]
    if not earlier:
        return (
            f"No {service.capitalize()} deployment is recorded before the first {what}."
        )
    trigger = earlier[-1]

    before = [window for window in windows if window.end <= trigger.time]
    bad = [window for window in windows if is_bad(window)]
    if not before:
        return f"There are no request metrics from before {trigger.id} to compare with."
    if not bad:
        return f"The request metrics do not show {failed} checkouts."
    onset = bad[0]
    if onset.end <= trigger.time:
        return (
            f"Checkouts already {failed} before {trigger.id}, so it did not start this."
        )
    if onset.begin > trigger.time + MAX_DELAY:
        return f"Checkouts began to {fail} more than 30 s after {trigger.id}."
    others = [
        other
        for other in deployments
        # What came after the first sign cannot have caused it.
        if other is not trigger and before[-1].end < other.time <= seen_at
    ]
    return Blame(trigger, before[-1], onset, others)


def provider_timeout(case: Case, windows: list[Window]) -> Cause | str:
    """Payments answers after Orders gave up, and this began with a Payments deployment.

    Like each rule: return the cause, or the first of its facts that is not shown.
    """
    timeouts = list(read_timeouts(case))
    if not timeouts:
        return "No trace shows Orders giving up on Payments."

    late, in_time = late_answers(case)
    if len(late) <= len(in_time):
        return (
            f"Of {len(timeouts)} requests that Orders gave up on, {len(late)} show "
            f"Payments answering too late and {len(in_time)} in time."
        )

    first = min(late, key=lambda timeout: timeout.reached_payments)
    found = blame(
        case,
        windows,
        "payments",
        first.reached_payments,
        "late answer",
        lambda window: window.failing,
    )
    if isinstance(found, str):
        return found
    against = [
        Citation(
            evidence_id=timeout.id,
            fact=f"Orders gave up, but Payments needed only {timeout.payments_ms:g} ms.",
            kind="direct",
        )
        for timeout in in_time[:3]
    ]
    return Cause(
        name="provider_timeout",
        description="Payments answers later than Orders is willing to wait.",
        trigger=found.trigger.id,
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
            *found.evidence_for("late answer"),
        ],
        evidence_against=against + found.evidence_against(),
    )


def in_trouble(window: Window) -> bool:
    return window.failing or window.slow


def slow_query(case: Case, windows: list[Window]) -> Cause | str:
    """A statement of Orders is slow itself, and this began with an Orders deployment."""
    steps = [step for step in read_database_steps(case) if step.service == "orders"]
    slow = slow_statements(case)
    if not slow:
        return "No trace shows a statement that is slow itself."
    first = min(slow, key=lambda step: step.time)
    found = blame(
        case,
        windows,
        "orders",
        first.time,
        "slow statement",
        in_trouble,
        "had trouble",
        "have trouble",
    )
    if isinstance(found, str):
        return found
    trigger = found.trigger

    # If this release is to blame, it was slow from the beginning.
    for step in steps:
        same = (step.revision, step.name) == (trigger.revision, first.name)
        if same and step.ended_well and step.work_ms < LONG_WORK_MS:
            return (
                f"{step.id} shows {trigger.revision} doing the same work in "
                f"{step.work_ms:g} ms, so {trigger.id} alone does not explain it."
            )
    before = [step for step in steps if step.time < trigger.time and step.ended_well]
    if not before:
        return f"No trace from before {trigger.id} shows the database."
    slowest = max(before, key=lambda step: step.work_ms)
    return Cause(
        name="slow_query",
        description="A database statement is slow itself, not only the wait for a "
        "connection. It keeps connections busy, so others may wait too.",
        trigger=trigger.id,
        evidence_for=[
            Citation(
                evidence_id=first.id,
                fact=f"“{first.name.removeprefix('db: ')}” waited {first.waited_ms:g} ms "
                f"for a connection, and then the statement itself took "
                f"{first.work_ms:g} ms.",
                kind="direct",
            ),
            Citation(
                evidence_id=slowest.id,
                fact="Before that, the database needed at most "
                f"{slowest.work_ms:g} ms for one step of a checkout in this case.",
                kind="circumstantial",
            ),
            *found.evidence_for("slow statement"),
        ],
        evidence_against=found.evidence_against(),
    )


def pool_starvation(case: Case, windows: list[Window]) -> Cause | str:
    """Orders keeps connections during other work, until there are none left."""
    held = kept_connections(case)
    if not held:
        return "No trace shows a connection that is kept during other work."
    empty = empty_pools(case)
    if not empty:
        return "No log shows that every database connection was taken."
    first, (item, usage) = min(held, key=lambda step: step.time), empty[0]
    found = blame(
        case,
        windows,
        "orders",
        min(first.time, item.event_time),
        "kept connection",
        in_trouble,
        "had trouble",
        "have trouble",
    )
    if isinstance(found, str):
        return found
    return Cause(
        name="pool_starvation",
        description="Orders keeps database connections while it does something else, so "
        "other requests find none.",
        trigger=found.trigger.id,
        evidence_for=[
            Citation(
                evidence_id=item.id,
                fact=f"All {usage.pool_size} database connections were taken, and "
                f"{usage.requests_waiting} requests were waiting.",
                kind="direct",
            ),
            Citation(
                evidence_id=first.id,
                fact=f"“{first.name.removeprefix('db: ')}” kept its connection during "
                f"“{first.other.name}” for {first.other.duration_ms:g} ms, which is not "
                f"database work. The database itself needed {first.work_ms:g} ms.",
                kind="direct",
            ),
            *found.evidence_for("kept connection"),
        ],
        evidence_against=found.evidence_against(),
    )


def validation_regression(case: Case, windows: list[Window]) -> Cause | str:
    """Orders refuses checkouts that it accepted before an Orders deployment."""
    refused = refusals(case)
    if not refused:
        return "No log shows a rule that refuses checkouts."
    first = refused[0]
    refusal = check(first.id, Refusal.model_validate, first.payload)
    found = blame(
        case,
        windows,
        "orders",
        first.event_time,
        "refusal",
        lambda window: window.refusing,
        "were refused",
        "be refused",
    )
    if isinstance(found, str):
        return found
    return Cause(
        name="validation_regression",
        description="Orders refuses checkouts that it accepted before.",
        trigger=found.trigger.id,
        evidence_for=[
            Citation(
                evidence_id=first.id,
                fact=f"Orders refused a checkout: {refusal.rule} {refusal.currency}.",
                kind="direct",
            ),
            *found.evidence_for("refusal"),
        ],
        evidence_against=found.evidence_against(),
    )


RULES = (provider_timeout, pool_starvation, slow_query, validation_regression)


def missing_metrics(case: Case, windows: list[Window]) -> list[str]:
    if not windows:
        return ["There are no request metrics for Orders."]
    if hole := uncovered(case, windows):
        seconds = f"{hole.total_seconds():g}"
        return [f"The request metrics do not cover {seconds} s of the window."]
    return []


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
    missing = missing_metrics(case, windows)
    bad = [window for window in windows if not window.healthy]
    if not missing and not bad:
        return Diagnosis(
            verdict="healthy",
            causes=[],
            evidence=cite(windows),
            missing_checks=[],
            next_step="Nothing to repair in this window.",
        )

    answers = [rule(case, windows) for rule in RULES]
    causes = [answer for answer in answers if isinstance(answer, Cause)]
    if causes:
        return Diagnosis(
            verdict="diagnosed",
            causes=causes[:3],
            evidence=cite(bad),
            missing_checks=[
                *missing,
                "Which of the changed settings does this.",
                "Whether it ends when the change is taken back.",
            ],
            next_step=f"Look at the changes in {causes[0].trigger} and decide whether to "
            "take them back. This case describes the past: check the shop as it is now "
            "first.",
        )
    return Diagnosis(
        verdict="insufficient_evidence",
        causes=[],
        evidence=cite(bad),
        missing_checks=[*missing, *(a for a in answers if isinstance(a, str))],
        next_step="Ask a person to investigate. The rules know only "
        f"{', '.join(rule.__name__ for rule in RULES)}.",
    )
