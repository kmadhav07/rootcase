"""Sends logs and spans to the collector. Losing them never slows or stops the shop.

Each record gets the next number of this service run before anything can lose it, so a
lost record leaves a hole. The last record is always "service stopped", so a lost end is
noticed too. Nothing is sent twice.
"""

import json
import os
import queue
import re
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock, Thread
from uuid import uuid4

import httpx
from fastapi import FastAPI, Request
from starlette.routing import Match

EVERY = 0.2  # Seconds between two batches.
WAITING = (
    10_000  # Records kept in memory. Newer ones are lost, and their numbers show it.
)
METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
PARENT = re.compile(r"00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}")

# The trace and span that the current request is in.
current: ContextVar[tuple[str | None, str | None]] = ContextVar(
    "current", default=(None, None)
)
# The revision that the current request began with. It keeps it until it is finished.
began_with: ContextVar[str | None] = ContextVar("began_with", default=None)


def typed(value: str | int | list[str]) -> dict:
    """OpenTelemetry's JSON says the type of every value."""
    if isinstance(value, int):
        return {"intValue": str(value)}
    if isinstance(value, list):
        return {"arrayValue": {"values": [typed(item) for item in value]}}
    return {"stringValue": value}


def attributes(fields: dict) -> list[dict]:
    return [{"key": key, "value": typed(value)} for key, value in fields.items()]


class Telemetry:
    def __init__(self, service: str, revision: str):
        self.service = service
        self.revision = revision
        # Whoever starts the service may choose the ID, to notice a run that got lost.
        self.run = os.environ.get("SHOP_RUN") or str(uuid4())
        self.sequence = 0
        self.lock = Lock()
        self.waiting = queue.Queue(WAITING)

    @contextmanager
    def sending(self) -> Iterator[None]:
        """Send in the background until this ends, then send what is left."""
        address = os.environ.get("SHOP_COLLECTOR", "http://127.0.0.1:4318")
        thread = Thread(target=self.send, args=(address,), daemon=True)
        thread.start()
        try:
            yield
        finally:
            self.log("service stopped")
            self.waiting.put(None)
            thread.join(timeout=5)

    def switch(self, revision: str) -> str:
        """Use another revision for new requests. Return the previous one."""
        with self.lock:
            previous, self.revision = self.revision, revision
        return previous

    def revision_now(self) -> str:
        return began_with.get() or self.revision

    def add(self, signal: str, record: dict, fields: dict) -> None:
        with self.lock:  # One at a time, so that the queue keeps the order.
            self.sequence += 1
            fields = {
                "sequence": self.sequence,
                "revision": self.revision_now(),
            } | fields
            try:
                self.waiting.put_nowait(
                    (signal, record | {"attributes": attributes(fields)})
                )
            except queue.Full:
                pass  # Its number is used, so the hole will be found.

    def log(self, message: str, level: str = "INFO", **fields) -> None:
        trace_id, span_id = current.get()
        record = {
            "timeUnixNano": str(time.time_ns()),
            "severityText": level,
            "body": {"stringValue": message},
        }
        if trace_id:
            record |= {"traceId": trace_id, "spanId": span_id}
        self.add("logs", record, fields)

    @contextmanager
    def span(self, name: str, **fields) -> Iterator[dict]:
        """Time a piece of work. Add to the given fields before it ends."""
        trace_id, parent_id = current.get()
        trace_id, span_id = trace_id or uuid4().hex, uuid4().hex[:16]
        before = current.set((trace_id, span_id))
        started = time.time_ns()
        try:
            yield fields
        except Exception as error:
            # Only the type: the text can hold an address or a customer's data.
            fields["error"] = type(error).__name__
            raise
        finally:
            current.reset(before)
            record = {
                "traceId": trace_id,
                "spanId": span_id,
                "name": name,
                "startTimeUnixNano": str(started),
                "endTimeUnixNano": str(time.time_ns()),
            }
            if parent_id:
                record["parentSpanId"] = parent_id
            self.add("traces", record, fields)

    def send(self, address: str) -> None:
        with httpx.Client(base_url=address, timeout=1) as collector:
            running = True
            while running:
                time.sleep(EVERY)
                batch = {"logs": [], "traces": []}
                while not self.waiting.empty():
                    item = self.waiting.get()
                    if item is None:
                        running = False
                        break
                    batch[item[0]].append(item[1])
                self.send_batch(collector, batch)

    def send_batch(self, collector: httpx.Client, batch: dict[str, list]) -> None:
        resource = {
            "attributes": attributes(
                {"service.name": self.service, "service.instance.id": self.run}
            )
        }
        logs = {"resource": resource, "scopeLogs": [{"logRecords": batch["logs"]}]}
        spans = {"resource": resource, "scopeSpans": [{"spans": batch["traces"]}]}
        bodies = {
            "logs": {"resourceLogs": [logs]},
            "traces": {"resourceSpans": [spans]},
        }
        for signal, body in bodies.items():
            if not batch[signal]:
                continue
            try:
                collector.post(f"/v1/{signal}", json=body).raise_for_status()
            except httpx.HTTPError as error:
                # Not sent again: if only the answer got lost, it would arrive twice.
                lost = f"{len(batch[signal])} {signal} lost: {type(error).__name__}"
                print(f"telemetry: {lost}", file=sys.stderr, flush=True)


def observe(app: FastAPI, telemetry: Telemetry, trusts_caller: bool = False) -> None:
    """Log every request before anything can fail, and time it.

    Only known methods and the pattern of the path are written, because a caller can put
    anything into a request. Only a service that is called by our own services may
    continue the caller's trace.
    """

    def known_path(request: Request) -> str:
        for route in app.routes:
            if route.matches(request.scope)[0] != Match.NONE:
                return route.path
        return "unknown path"

    @app.middleware("http")
    async def follow(request: Request, call_next):
        method = request.method if request.method in METHODS else "OTHER"
        path = known_path(request)
        began_with.set(telemetry.revision)
        parent = PARENT.fullmatch(request.headers.get("traceparent", ""))
        if trusts_caller and parent:
            current.set((parent[1], parent[2]))

        with telemetry.span(f"{method} {path}", status=500) as fields:
            trace_id = current.get()[0]
            telemetry.log("request started", method=method, path=path)
            record = {
                "event": "started",
                "request_id": trace_id,
                "method": method,
                "path": path,
            }
            print(json.dumps(record), flush=True)  # Visible without a collector.
            response = await call_next(request)
            fields["status"] = response.status_code
            return response


def trace_header() -> dict[str, str]:
    """Lets the next service continue the current trace."""
    trace_id, span_id = current.get()
    return {"traceparent": f"00-{trace_id}-{span_id}-01"}
