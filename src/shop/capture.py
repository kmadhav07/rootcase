"""Capture a shop of its own under steady load, then clean up.

uv run python -m shop.capture
uv run python -m shop.capture --revision pay-r3 --at 60

The folder it leaves holds everything that is needed to seal a case. It must not be
shown to the investigator: capture.json says what was done.
"""

import argparse
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import Event, Thread
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row

from shop import database
from shop.revisions import REVISIONS, service_of

ROOT = Path(__file__).parents[2]
SAMPLE_EVERY = 5  # Seconds between two memory samples.
CLOCKS_MAY_DIFFER = (
    0.5  # Seconds. Much less than the 2 s that Orders waits for Payments.
)
# One file for each table, without card data and customer IDs, and without the state that
# an order had in the end: only the history can say what it was at the cutoff.
TABLES = {
    "orders": """
        SELECT id::text AS order_id, amount_minor, currency
        FROM orders.orders ORDER BY created_at, id
    """,
    "history": """
        SELECT order_id::text, state, since FROM orders.history ORDER BY id
    """,
    "payments": """
        SELECT operation_id::text, order_id::text, kind, amount_minor, currency,
               created_at AS at
        FROM payments.events ORDER BY id
    """,
    "ledger": """
        SELECT operation_id::text, order_id::text, amount_minor, currency,
               created_at AS at
        FROM payments.ledger ORDER BY id
    """,
}


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def request(url: str, body: dict | None = None) -> dict:
    data = None if body is None else json.dumps(body).encode()
    asked = urllib.request.Request(url, data, {"Content-Type": "application/json"})
    with urllib.request.urlopen(asked, timeout=5) as answer:
        return json.load(answer)


def answers(url: str, body: dict | None = None) -> bool:
    try:
        request(url, body)
    except OSError:
        return False
    return True


class Shop:
    """One database, one collector, Orders and Payments, used by this capture only."""

    def __init__(self, environment: str, folder: Path):
        self.environment = environment
        self.folder = folder
        self.telemetry = folder / "telemetry.jsonl"
        self.ports = {
            name: free_port()
            for name in ("postgres", "collector", "orders", "payments")
        }
        self.processes: dict[str, subprocess.Popen] = {}
        self.runs: list[dict[str, str]] = []  # Every start of a service.
        self.settings = {
            "SHOP_DATABASE_PORT": str(self.ports["postgres"]),
            "SHOP_COLLECTOR_PORT": str(self.ports["collector"]),
            "SHOP_TELEMETRY": str(folder.resolve()),
            "SHOP_USER": f"{os.getuid()}:{os.getgid()}",
            "SHOP_DATABASE": f"host=127.0.0.1 port={self.ports['postgres']} dbname=shop",
            "SHOP_COLLECTOR": self.url("collector"),
            "SHOP_PAYMENTS": self.url("payments"),
        }

    def url(self, name: str) -> str:
        return f"http://127.0.0.1:{self.ports[name]}"

    def compose(self, *command: str) -> str:
        # Its own session, so Ctrl-C reaches only this program, which then cleans up.
        done = subprocess.run(
            ["docker", "compose", "-p", self.environment, *command],
            cwd=ROOT,
            env=os.environ | self.settings,
            capture_output=True,
            text=True,
            start_new_session=True,
            check=False,
        )
        if done.returncode:
            raise RuntimeError(f"docker compose {command[0]}: {done.stderr.strip()}")
        return done.stdout

    def run(self, name: str, command: list[str], **settings: str) -> None:
        with (self.folder / f"{name}.log").open("w") as log:
            self.processes[name] = subprocess.Popen(
                command,
                env=os.environ | self.settings | settings,
                stdout=log,
                stderr=log,
                start_new_session=True,
            )

    def start(self) -> None:
        self.compose("up", "-d", "--wait")
        self.wait_until_healthy("collector", "/v1/logs", {"resourceLogs": []})
        database.apply_schema(self.settings["SHOP_DATABASE"])
        for name in ("payments", "orders"):
            self.start_service(name)
        for name in ("payments", "orders"):
            self.wait_until_healthy(name)

    def start_service(self, name: str) -> None:
        command = [sys.executable, "-m", "uvicorn", f"shop.{name}:app"]
        command += ["--port", str(self.ports[name])]
        # The title makes the process findable. uvicorn itself ignores it.
        command += ["--header", f"X-Shop:{self.environment}"]
        # Listed before it starts, so a run that never sends anything is missed.
        run = str(uuid4())
        self.runs.append({"service": name, "run": run})
        self.run(name, command, SHOP_RUN=run)

    def wait_until_healthy(
        self, name: str, path: str = "/health", body: dict | None = None
    ) -> None:
        deadline = time.monotonic() + 30
        while not answers(self.url(name) + path, body):
            process = self.processes.get(name)
            if process and process.poll() is not None:
                # Its log is deleted with the folder, so say now what went wrong.
                log = (self.folder / f"{name}.log").read_text()
                raise RuntimeError(f"{name} stopped: {log[-1000:].strip()}")
            if time.monotonic() > deadline:
                raise RuntimeError(f"{name} did not start")
            time.sleep(0.1)

    def stop(self, name: str) -> None:
        """Let it finish its open requests, but not forever."""
        process = self.processes.get(name)
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            raise RuntimeError(f"{name} did not stop") from None

    def save_tables(self) -> None:
        address = self.settings["SHOP_DATABASE"]
        for name, query in TABLES.items():
            # No service may read the tables of the other one.
            with (
                psycopg.connect(
                    address, user=database.ADMIN, row_factory=dict_row
                ) as connection,
                (self.folder / f"{name}.jsonl").open("w") as file,
            ):
                for row in connection.execute(query):
                    file.write(json.dumps(row, default=datetime.isoformat) + "\n")

    def clock_ahead(self) -> float:
        """Seconds. The database must have the time that sets the cutoff."""
        address = self.settings["SHOP_DATABASE"]
        with psycopg.connect(address, user="orders_app") as connection:
            before = time.time()
            [database_time] = connection.execute(
                "SELECT extract(epoch FROM clock_timestamp())::float8"
            ).fetchone()
            return same_clock(database_time, (before + time.time()) / 2)

    def clean_up(self) -> None:
        for process in self.processes.values():
            if process.poll() is None:
                process.kill()
                process.wait()
        self.compose("down", "-v")


def same_clock(database_time: float, own_time: float) -> float:
    ahead = database_time - own_time
    if abs(ahead) > CLOCKS_MAY_DIFFER:
        raise RuntimeError(
            f"the database's clock is {ahead:+.1f} s off. Restarting Docker sets it"
        )
    return ahead


def megabytes(text: str) -> float:
    """Read a size such as '37.5MiB' as Docker prints it."""
    size, unit = re.fullmatch(r"([\d.]+)([KMG]?i?B)", text.strip()).groups()
    scale = {"B": 1 / 1024**2, "KiB": 1 / 1024, "MiB": 1, "GiB": 1024}
    return float(size) * scale[unit]


def memory_now(shop: Shop) -> dict[str, float]:
    found = {}
    for name, process in list(shop.processes.items()):
        done = subprocess.run(
            ["ps", "-o", "rss=", "-p", str(process.pid)],
            capture_output=True,
            text=True,
            check=False,
        )
        if done.stdout.strip():
            found[name] = int(done.stdout) / 1024
    done = subprocess.run(
        ["docker", "stats", "--no-stream", "--format", "{{.Name}} {{.MemUsage}}"],
        capture_output=True,
        text=True,
        check=False,
    )
    for line in done.stdout.splitlines():
        name, used, *_ = line.split()
        if name.startswith(shop.environment):
            found[name.removeprefix(f"{shop.environment}-").split("-")[0]] = megabytes(
                used
            )
    return found


@contextmanager
def watching_memory(shop: Shop) -> Iterator[dict[str, float]]:
    """Keep the highest value of each part. Short peaks between samples are missed."""
    highest: dict[str, float] = {}
    done = Event()

    def watch():
        while True:
            for name, value in memory_now(shop).items():
                highest[name] = round(max(value, highest.get(name, 0)), 1)
            if done.wait(SAMPLE_EVERY):
                return

    thread = Thread(target=watch, daemon=True)
    thread.start()
    try:
        yield highest
    finally:
        done.set()
        thread.join(timeout=10)


def plan(revision: str | None, at: float) -> list[tuple[float, str, str]]:
    """Harmless deployments always happen, so a deployment alone proves nothing."""
    steps = [(at / 3, "orders", "ord-r2"), (at * 2 / 3, "payments", "pay-r2")]
    if revision:
        steps.append((at, service_of(revision), revision))
    return steps


def iso(moment: float) -> str:
    text = datetime.fromtimestamp(moment, UTC).isoformat(timespec="milliseconds")
    return text.replace("+00:00", "Z")


def sleep_until(moment: float) -> None:
    time.sleep(max(0.0, moment - time.time()))


def length_at(cutoff: float, file: Path) -> int:
    """What has arrived by the cutoff is all that anyone could have known then."""
    sleep_until(cutoff)
    length = file.stat().st_size
    late = time.time() - cutoff
    if late > 0.5:  # A slow deployment or a sleeping computer.
        raise RuntimeError(f"the length was read {late:.1f} s after the cutoff")
    return length


def load_command(
    orders: str, rate: int, seconds: int, cutoff: float, summary: Path
) -> list[str]:
    settings = {
        "ORDERS": orders,
        "RATE": rate,
        "SECONDS": seconds,
        "CUTOFF_MS": round(cutoff * 1000),
        "SUMMARY": summary,
    }
    command = ["k6", "run", "--quiet", "--no-usage-report", "--log-format", "raw"]
    command += ["--console-output", str(summary.with_name("presses.jsonl"))]
    for name, value in settings.items():
        command += ["-e", f"{name}={value}"]
    return [*command, str(Path(__file__).with_name("load.js"))]


def measure(shop: Shop, seconds: int, rate: int, steps: list) -> dict:
    """Send the load, deploy, and note how long the file is at the cutoff."""
    summary = shop.folder / "k6.json"
    start = round(time.time() + 1, 3)
    cutoff = start + seconds
    command = load_command(shop.url("orders"), rate, seconds, cutoff, summary)

    with watching_memory(shop) as highest:
        sleep_until(start)
        shop.run("k6", command)
        print(f"sending {rate} checkouts a second for {seconds} s", flush=True)
        deployments = []
        for after, service, revision in steps:
            sleep_until(start + after)
            answer = request(f"{shop.url(service)}/revision", {"revision": revision})
            deployments.append({"service": service, **answer})
        bytes_at_cutoff = length_at(cutoff, shop.telemetry)
        clock_ahead = shop.clock_ahead()

    unknown = {"collector", "k6", "orders", "payments", "postgres"} - set(highest)
    if unknown:
        raise RuntimeError(f"memory was not measured: {', '.join(sorted(unknown))}")
    if shop.processes["k6"].wait(timeout=60):
        raise RuntimeError(f"k6 failed: {(shop.folder / 'k6.log').read_text()}")
    load = json.loads(summary.read_text())
    summary.unlink()
    return {
        "environment": shop.environment,
        "start": iso(start),
        "cutoff": iso(cutoff),
        "bytes_at_cutoff": bytes_at_cutoff,
        "database_clock_ahead_s": round(clock_ahead, 3),
        "runs": shop.runs,
        "deployments": deployments,
        "load": {"rate": rate, **load},
        "highest_memory_mb": dict(sorted(highest.items())),
    }


def capture(
    parent: Path, seconds: int, rate: int, revision: str | None, at: float
) -> Path:
    """Return the new folder. If anything goes wrong, no folder is left."""
    name = f"{datetime.now(UTC):%Y%m%d-%H%M%S}-{uuid4().hex[:6]}"
    partial = parent / f".partial-{name}"
    try:
        partial.mkdir(parents=True)
        shop = Shop(f"shop-{name}", partial)
        print(f"starting {shop.environment}", flush=True)
        try:
            shop.start()
            facts = measure(shop, seconds, rate, plan(revision, at))
            shop.stop("orders")
            shop.stop("payments")
            shop.compose("stop", "collector")  # It writes what it still holds.
            shop.save_tables()
            (partial / "capture.json").write_text(json.dumps(facts, indent=2) + "\n")
        finally:
            # From here on, Ctrl-C must not stop the cleaning.
            for number in (signal.SIGINT, signal.SIGTERM):
                signal.signal(number, signal.SIG_IGN)
            first_error = sys.exception()
            try:
                shop.clean_up()
            except RuntimeError as error:
                if first_error is None:
                    raise
                print(f"cleaning up failed too: {error}", file=sys.stderr)
        return partial.rename(parent / f"capture-{name}")
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise


def interrupt(*_) -> None:
    raise KeyboardInterrupt


def main() -> int:
    parser = argparse.ArgumentParser(prog="shop.capture")
    parser.add_argument("--seconds", type=int, default=150, help="from start to cutoff")
    parser.add_argument("--rate", type=int, default=10, help="checkouts a second")
    parser.add_argument(
        "--revision",
        choices=[revision for own in REVISIONS.values() for revision in own],
        help="switch its service to this one",
    )
    parser.add_argument("--at", type=float, default=60, help="seconds until the switch")
    parser.add_argument("--folder", type=Path, default=Path("captures"))
    options = parser.parse_args()
    if not 0 < options.at < options.seconds:
        parser.error("--at must be between 0 and --seconds")

    # Also for Ctrl-C: a program that a shell starts in the background ignores it.
    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, interrupt)
    try:
        folder = capture(
            options.folder, options.seconds, options.rate, options.revision, options.at
        )
    except KeyboardInterrupt:
        print("interrupted: everything was cleaned up", file=sys.stderr)
        return 130
    except (
        RuntimeError,
        OSError,
        subprocess.SubprocessError,
        psycopg.Error,
    ) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(f"captured {folder}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
