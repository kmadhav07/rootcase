"""The revisions of each service, and two ways to deploy one.

A revision is a set of settings, so the diff of a deployment is computed, never written
by hand. Most changes are harmless. New settings are switched while the service runs. New
code needs a restart: whoever starts the service then says which revision it replaces.
"""

import json
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from shop.telemetry import Telemetry

REVISIONS = {
    "orders": {
        "ord-r1": {
            "code.build": "orders-118",
            "receipt.title": "Thank you",
            "receipt.footer": "help-centre",
            "receipt.send": "after_answer",
            "receipt.greeting": "same_for_all",
            "checkout.rules": "rules-4",
            "docs.runbook": "orders-1",
        },
        "ord-r2": {
            "code.build": "orders-118",
            "receipt.title": "Thanks for your order",
            "receipt.footer": "help-centre-and-returns",
            "receipt.send": "after_answer",
            "receipt.greeting": "same_for_all",
            "checkout.rules": "rules-4",
            "docs.runbook": "orders-1",
        },
        "ord-r3": {
            "code.build": "orders-118",
            "receipt.title": "Your order is on its way",
            "receipt.footer": "help-centre-and-returns",
            "receipt.send": "with_confirmation",
            "receipt.greeting": "same_for_all",
            "checkout.rules": "rules-4",
            "docs.runbook": "orders-3",
        },
        "ord-r4": {
            "code.build": "orders-118",
            "receipt.title": "Thanks for your order",
            "receipt.footer": "help-centre-and-chat",
            "receipt.send": "after_answer",
            "receipt.greeting": "by_earlier_orders",
            "checkout.rules": "rules-4",
            "docs.runbook": "orders-4",
        },
        "ord-r5": {
            "code.build": "orders-118",
            "receipt.title": "Thanks for shopping with us",
            "receipt.footer": "help-centre-and-returns",
            "receipt.send": "after_answer",
            "receipt.greeting": "same_for_all",
            "checkout.rules": "rules-5",
            "docs.runbook": "orders-5",
        },
    },
    "payments": {
        "pay-r1": {
            "code.build": "payments-73",
            "fraud.review": "after_answer",
            "statement.text": "SHOP",
            "docs.runbook": "payments-1",
        },
        "pay-r2": {
            "code.build": "payments-73",
            "fraud.review": "after_answer",
            "statement.text": "SHOP ONLINE",
            "docs.runbook": "payments-2",
        },
        "pay-r3": {
            "code.build": "payments-73",
            "fraud.review": "before_charge",
            "statement.text": "SHOP ONLINE STORE",
            "docs.runbook": "payments-3",
        },
    },
}
# A capture can bring its own table, so that a name does not mean the same every time.
if own_table := os.environ.get("SHOP_REVISIONS"):
    REVISIONS = json.loads(Path(own_table).read_text())


def first(service: str) -> str:
    """The revision that a service starts with."""
    return os.environ.get("SHOP_REVISION") or next(iter(REVISIONS[service]))


def diff(old: dict[str, str], new: dict[str, str]) -> list[str]:
    """Every revision of a service has the same settings, so only values can differ."""
    return [
        f"{name}: {old[name]} -> {new[name]}"
        for name in sorted(old)
        if old[name] != new[name]
    ]


def service_of(revision: str) -> str:
    [service] = [name for name, own in REVISIONS.items() if revision in own]
    return service


class Switch(BaseModel):
    revision: str


def allow_switching(app: FastAPI, telemetry: Telemetry) -> None:
    """Add POST /revision. It stands in for a real deployment, without a restart."""
    revisions = REVISIONS[telemetry.service]

    def deploy(revision: str, previous: str) -> None:
        telemetry.log(
            "deployment finished",
            revision=revision,
            previous=previous,
            diff=diff(revisions[previous], revisions[revision]),
        )

    if replaced := os.environ.get("SHOP_REPLACES"):
        deploy(telemetry.revision, replaced)

    @app.post("/revision")
    def switch(wanted: Switch) -> dict[str, str]:
        if wanted.revision not in revisions:
            raise HTTPException(404, "unknown revision")
        previous = telemetry.switch(wanted.revision)
        deploy(wanted.revision, previous)
        return {"previous": previous, "revision": wanted.revision}
