"""The orders of a capture as they were at a moment, whatever happened to them later.

The tables were saved after the shop had stopped. So the state is worked out from the
times that the database set, never from how the tables looked in the end.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, BaseModel


class Payment(BaseModel):
    operation_id: str
    order_id: str
    kind: Literal["requested", "charged", "declined", "refused"]
    at: AwareDatetime


class Change(BaseModel):
    order_id: str
    state: Literal["pending", "confirmed", "declined", "failed"]
    since: AwareDatetime


class Saved(BaseModel):
    order_id: str
    amount_minor: int
    currency: str


@dataclass(frozen=True)
class Order:
    order_id: str
    amount_minor: int
    currency: str
    since: datetime  # When it was first saved.
    state: str
    changed: datetime  # When this state began.
    payments: tuple[Payment, ...]  # In the order they happened.


def read[Row: BaseModel](file: Path, kind: type[Row]) -> list[Row]:
    return [kind.model_validate_json(line) for line in file.open("rb")]


def orders_at(folder: Path, moment: datetime) -> list[Order]:
    """Return every order that existed at this moment, the oldest first."""
    saved = {row.order_id: row for row in read(folder / "orders.jsonl", Saved)}
    changes, payments = defaultdict(list), defaultdict(list)
    for row in read(folder / "history.jsonl", Change):
        if row.since <= moment:
            changes[row.order_id].append(row)
    for row in read(folder / "payments.jsonl", Payment):
        if row.at <= moment:
            payments[row.order_id].append(row)

    if unknown := payments.keys() - changes.keys():
        raise ValueError(f"payments for orders that do not exist: {sorted(unknown)}")
    if unknown := changes.keys() - saved.keys():
        raise ValueError(f"a history of orders that do not exist: {sorted(unknown)}")

    orders = []
    for order_id, own in changes.items():
        own.sort(key=lambda change: change.since)
        paid = sorted(payments[order_id], key=lambda payment: payment.at)
        order = saved[order_id]
        orders.append(
            Order(
                order_id=order_id,
                amount_minor=order.amount_minor,
                currency=order.currency,
                since=own[0].since,
                state=own[-1].state,
                changed=own[-1].since,
                payments=tuple(paid),
            )
        )
    return sorted(orders, key=lambda order: (order.since, order.order_id))
