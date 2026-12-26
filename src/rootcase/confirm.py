"""Do the records support a cause that a model claims? Plain code, no model, no label.

That a cited record exists proves nothing (rootcase.guardrails). Here the records are read:

supported      The rules find the same cause and the same beginning, and the answer cites
               at least one record that shows the cause itself. If the cause needs a
               second fact, the check may add it, and says so.
not confirmed  A record contradicts the claim.
not checked    Neither. A claim without support is not a contradicted one.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from rootcase import rules
from rootcase.case import Case, StrictModel, Text
from rootcase.guardrails import ClaimedCause
from rootcase.rules import Citation, Window

# A deployment works at once in this shop, and it gets about ten checkouts a second. So a
# release that breaks it cannot leave a hundred checkouts well. A window can overlap a
# release: right ones have up to 3 such seconds in the 40 development cases.
HEALTHY_AFTER = timedelta(seconds=10)


class Confirmation(StrictModel):
    """The records that decide a mark are kept apart by who brought them.

    `citations` is a result of its own: does the answer itself cite a record for each
    fact that its cause needs? None: the rules did not find this cause, so nobody knows.
    """

    mark: Literal["supported", "not confirmed", "not checked"]
    reason: Text
    citations: Literal["complete", "partial", "none"] | None = None
    cited: list[Citation]  # The model cited them for this cause.
    added: list[Citation]  # It did not. Plain code found them.


def marked(
    cause: ClaimedCause,
    mark: str,
    reason: str,
    evidence: list[Citation],
    citations: str | None = None,
) -> Confirmation:
    references = cause.evidence_for + cause.evidence_against
    own = {cause.trigger} | {reference.evidence_id for reference in references}
    return Confirmation(
        mark=mark,
        reason=reason,
        citations=citations,
        cited=[item for item in evidence if item.evidence_id in own],
        added=[item for item in evidence if item.evidence_id not in own],
    )


@dataclass
class Sign:
    """A record that shows a cause itself."""

    id: str
    time: datetime
    fact: str

    def cite(self) -> Citation:
        return Citation(evidence_id=self.id, fact=self.fact, kind="direct")


def fact_of(step: rules.DatabaseStep) -> str:
    name = step.name.removeprefix("db: ")
    if step.other and step.other.duration_ms > step.work_ms:
        return (
            f"“{name}” kept its connection during “{step.other.name}” for "
            f"{step.other.duration_ms:g} ms. The database itself needed "
            f"{step.work_ms:g} ms."
        )
    return f"The statement “{name}” itself took {step.work_ms:g} ms."


def signs(case: Case, name: str) -> list[list[Sign]]:
    """What the records show of a cause. Each list is one of the facts that it needs."""
    if name == "provider_timeout":
        late, _ = rules.late_answers(case)
        return [
            [
                Sign(
                    t.id,
                    t.reached_payments,
                    f"Orders waited {t.waited_ms:g} ms, and Payments needed "
                    f"{t.payments_ms:g} ms.",
                )
                for t in late
            ]
        ]
    if name == "slow_query":
        return [[Sign(s.id, s.time, fact_of(s)) for s in rules.slow_statements(case)]]
    if name == "pool_starvation":
        return [
            [Sign(s.id, s.time, fact_of(s)) for s in rules.kept_connections(case)],
            [
                Sign(item.id, item.event_time, "Every database connection was taken.")
                for item, _ in rules.empty_pools(case)
            ],
        ]
    if name == "validation_regression":
        return [
            [
                Sign(item.id, item.event_time, "Orders refused a checkout.")
                for item in rules.refusals(case)
            ]
        ]
    return []


def excluded(case: Case, name: str, windows: list[Window]) -> list[Citation]:
    """Records that show something else instead. Asked only if no sign was found."""
    others = []
    if name == "slow_query":
        [others, _] = signs(case, "pool_starvation")
    elif name == "pool_starvation":
        [others] = signs(case, "slow_query")
    elif name == "provider_timeout":
        _, in_time = rules.late_answers(case)
        others = [
            Sign(
                t.id,
                t.reached_payments,
                f"Orders gave up, but Payments needed only {t.payments_ms:g} ms.",
            )
            for t in in_time
        ]
    if others:
        return [min(others, key=lambda sign: sign.time).cite()]

    # The metrics cover every checkout, so here "none" means none.
    counted = {
        "provider_timeout": ("failed", [w.failed for w in windows]),
        "validation_regression": ("was refused", [w.refused for w in windows]),
    }
    if name not in counted or rules.missing_metrics(case, windows):
        return []
    what, counts = counted[name]
    if any(counts) or any(window.hanging for window in windows):
        return []
    trouble = next((w for w in windows if w.hurting), windows[-1])
    fact = f"Of all answered checkouts none {what}. {trouble.summary}"
    return [Citation(evidence_id=trouble.id, fact=fact, kind="direct")]


def contradictions(case: Case, cause: ClaimedCause) -> list[Citation]:
    trigger = next(
        (d for d in rules.read_deployments(case) if d.id == cause.trigger), None
    )
    if trigger is None:
        fact = f"{cause.trigger} is no recorded change, so nothing began with it."
        return [Citation(evidence_id=cause.trigger, fact=fact, kind="direct")]

    windows = rules.read_windows(case)
    bad = next((window for window in windows if window.hurting), None)
    if not bad:
        silent = not all(window.healthy for window in windows)
        if silent or rules.missing_metrics(case, windows):
            return []
        fact = f"There was no trouble in the whole window. {windows[-1].summary}"
        return [Citation(evidence_id=windows[-1].id, fact=fact, kind="direct")]

    [found, *_] = signs(case, cause.name) or [[]]
    against = [] if found else excluded(case, cause.name, windows)
    if bad.end <= trigger.time:
        fact = f"There was trouble before {trigger.id}: {bad.summary}"
        against.append(Citation(evidence_id=bad.id, fact=fact, kind="direct"))
    early = [sign for sign in found if sign.time < trigger.time]
    if early:
        first = min(early, key=lambda sign: sign.time)
        fact = f"{first.fact} That was before {trigger.id}."
        against.append(Citation(evidence_id=first.id, fact=fact, kind="direct"))
    well = [
        window
        for window in windows
        if window.healthy
        and window.end <= bad.end
        and window.end - max(window.begin, trigger.time) >= HEALTHY_AFTER
    ]
    if well:
        seconds = (well[-1].end - trigger.time).total_seconds()
        fact = f"{seconds:.0f} s after {trigger.id} all was well: {well[-1].summary}"
        against.append(Citation(evidence_id=well[-1].id, fact=fact, kind="direct"))
    return against


def support(case: Case, cause: ClaimedCause) -> Confirmation:
    rule = {rule.__name__: rule for rule in rules.RULES}.get(cause.name)
    if rule is None:
        return marked(cause, "not checked", "No rule knows this cause.", [])
    found = rule(case, rules.read_windows(case))
    if isinstance(found, str):
        return marked(cause, "not checked", found, [])
    if found.trigger != cause.trigger:
        reason = (
            f"The records show this cause, but it can have begun with {found.trigger}."
        )
        return marked(cause, "not checked", reason, found.evidence_for)

    ids = {reference.evidence_id for reference in cause.evidence_for}
    needed = signs(case, cause.name)
    cited = [next((s for s in facts if s.id in ids), None) for facts in needed]
    if not any(cited):
        reason = "None of the cited records shows this cause itself. Others do."
        return marked(cause, "not checked", reason, found.evidence_for, "none")
    shown = [sign for sign in cited if sign]
    left_out = [
        min(facts, key=lambda sign: sign.time)
        for facts, sign in zip(needed, cited, strict=True)
        if not sign
    ]
    reasons = [f"{sign.id} shows it. {sign.fact}" for sign in shown]
    reasons += [f"The answer does not cite {s.id}. {s.fact}" for s in left_out]
    evidence = [
        *(sign.cite() for sign in shown + left_out),
        *(c for c in found.evidence_for if c.kind == "circumstantial"),
        *found.evidence_against,
    ]
    citations = "partial" if left_out else "complete"
    return marked(cause, "supported", " ".join(reasons), evidence, citations)


def confirm(case: Case, cause: ClaimedCause) -> Confirmation:
    try:
        if against := contradictions(case, cause):
            reason = " ".join(citation.fact for citation in against)
            return marked(cause, "not confirmed", reason, against)
        return support(case, cause)
    except ValueError as error:
        reason = f"A record cannot be read: {error}"
        return marked(cause, "not checked", reason, [])
