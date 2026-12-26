"""The revisions of each service, and a simulated way to switch between them.

A revision is a set of settings, so the diff of a deployment is computed, never written
by hand. Most changes are harmless.
"""

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from shop.telemetry import Telemetry

REVISIONS = {
    "orders": {
        "ord-r1": {
            "receipt.title": "Thank you",
            "receipt.footer": "help-centre",
            "docs.runbook": "orders-1",
        },
        "ord-r2": {
            "receipt.title": "Thanks for your order",
            "receipt.footer": "help-centre-and-returns",
            "docs.runbook": "orders-1",
        },
    },
    "payments": {
        "pay-r1": {
            "fraud.review": "after_answer",
            "statement.text": "SHOP",
            "docs.runbook": "payments-1",
        },
        "pay-r2": {
            "fraud.review": "after_answer",
            "statement.text": "SHOP ONLINE",
            "docs.runbook": "payments-2",
        },
        "pay-r3": {
            "fraud.review": "before_charge",
            "statement.text": "SHOP ONLINE STORE",
            "docs.runbook": "payments-3",
        },
    },
}


def diff(old: dict[str, str], new: dict[str, str]) -> list[str]:
    lines = []
    for name in sorted(old | new):
        if name not in new:
            lines.append(f"{name}: removed")
        elif name not in old:
            lines.append(f"{name}: added {new[name]}")
        elif old[name] != new[name]:
            lines.append(f"{name}: {old[name]} -> {new[name]}")
    return lines


class Switch(BaseModel):
    revision: str


def allow_switching(app: FastAPI, telemetry: Telemetry) -> None:
    """Add POST /revision. It stands in for a real deployment, without a restart."""
    revisions = REVISIONS[telemetry.service]
    if telemetry.revision not in revisions:
        raise ValueError(f"unknown revision {telemetry.revision!r}")

    @app.post("/revision")
    def switch(wanted: Switch) -> dict[str, str]:
        if wanted.revision not in revisions:
            raise HTTPException(404, "unknown revision")
        previous = telemetry.switch(wanted.revision)
        telemetry.log(
            "deployment finished",
            revision=wanted.revision,
            previous=previous,
            diff=diff(revisions[previous], revisions[wanted.revision]),
        )
        return {"previous": previous, "revision": wanted.revision}
