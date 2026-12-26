"""Decide for each order if its customer was harmed, and how it stood at the cutoff.

The rules are in PLAN.md section 4. This reads what the shop itself knew: its orders, its
payment events and its telemetry. The provider's own books are kept for an independent
check in evals, so they are never read here.
"""

from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from rootcase.case import HarmedOrder, ImpactV2, WithoutOrder, count_orders
from rootcase.snapshot import Order
from rootcase.telemetry import Record

DEADLINE = timedelta(seconds=30)  # From the first attempt. PLAN.md chose this number.
RULE = (
    "orders that met a technical error, had no final answer 30 s after the first "
    "attempt, or need reconciliation, between start and cutoff"
)
SAVING = "db: save order and operation"


def time_of(nanoseconds: int) -> datetime:
    return datetime.fromtimestamp(nanoseconds / 1e9, UTC)


class Request:
    """What the telemetry says about one checkout request, up to the cutoff."""

    def __init__(self):
        self.began: datetime | None = None
        self.checkout: str | None = None  # The same for each attempt of a customer.
        self.order_id: str | None = None
        self.status: int | None = None  # None: it had not ended.
        self.tried_to_save = False
        self.refused_by_a_rule = False

    @property
    def met_an_error(self) -> bool:
        return self.status is not None and self.status >= 500

    @property
    def was_malformed(self) -> bool:
        is_refused = self.status is not None and 400 <= self.status < 500
        return is_refused and not self.refused_by_a_rule

    @property
    def was_rejected(self) -> bool:
        """It has ended, and it is certain that no order was saved."""
        return self.status is not None and not self.tried_to_save


def read_requests(records: Iterable[Record], cutoff: datetime) -> list[Request]:
    requests = defaultdict(Request)
    for record in records:
        if record.service != "orders" or time_of(record.end_ns) > cutoff:
            continue
        request = requests[record.trace_id]
        if (
            record.name == "request started"
            and record.fields.get("path") == "/checkout"
        ):
            request.began = time_of(record.time_ns)
        elif record.name == "checkout received":
            request.checkout = record.fields["checkout"]
        elif record.name in ("order saved", "order found"):
            request.order_id = record.fields["order"]
        elif record.name == "POST /checkout":
            request.status = record.fields["status"]
        elif record.name == SAVING:
            # Without a connection, nothing was sent to the database.
            request.tried_to_save = record.fields.get("error") != "PoolTimeout"
        elif record.name == "checkout refused":
            request.refused_by_a_rule = True
    checkouts = [request for request in requests.values() if request.began]
    # An attempt that failed before the order was saved belongs to it all the same.
    orders = {own.checkout: own.order_id for own in checkouts if own.order_id}
    for request in checkouts:
        if request.checkout and not request.order_id:
            request.order_id = orders.get(request.checkout)
    return checkouts


def state_of(order: Order, is_past_deadline: bool) -> str:
    """The first row of the table in PLAN.md that fits."""
    kinds = [payment.kind for payment in order.payments]
    charges = kinds.count("charged")
    is_confirmed = order.state == "confirmed"
    if charges > 1 or (is_confirmed and not charges and is_past_deadline):
        return "needs_reconciliation"
    if charges and not is_confirmed and is_past_deadline:
        return "charged_but_unconfirmed"
    if charges and is_confirmed:
        return "completed"
    if order.state == "declined" or "declined" in kinds:
        return "declined"
    if order.state == "failed" or "refused" in kinds:
        return "failed"
    return "stuck" if is_past_deadline else "in_progress"


def count_impact(
    orders: Iterable[Order], records: Iterable[Record], cutoff: datetime
) -> ImpactV2:
    attempts, without_order = defaultdict(list), []
    for request in read_requests(records, cutoff):
        if request.order_id:
            attempts[request.order_id].append(request)
        elif not request.was_malformed:
            without_order.append(request)

    harmed = []
    for order in orders:
        own = attempts[order.order_id]
        first = min([order.since, *(request.began for request in own)])
        finished = cutoff if order.state == "pending" else order.changed
        state = state_of(order, is_past_deadline=cutoff - first > DEADLINE)
        if (
            any(request.met_an_error for request in own)
            or finished - first > DEADLINE
            or state in ("needs_reconciliation", "failed")
        ):
            harmed.append(
                HarmedOrder(
                    order_id=order.order_id,
                    state=state,
                    amount_minor=order.amount_minor,
                    currency=order.currency,
                )
            )

    rejected = sum(request.was_rejected for request in without_order)
    return ImpactV2(
        status="measured",
        cohort_rule=RULE,
        as_of=cutoff,
        counts=count_orders(harmed),
        harmed=harmed,
        requests_without_order=WithoutOrder(
            not_confirmed_saved=len(without_order) - rejected, rejected=rejected
        ),
    )
