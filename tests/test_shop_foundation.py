"""M1-01: two separate services, two database roles, one plain SQL schema.

These tests need the real database: docker compose up -d --wait
"""

import ast
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from importlib.util import resolve_name
from pathlib import Path

import psycopg
import pytest
from shop_tools import (
    ADD_ORDER,
    SERVICES,
    free_port,
    health,
    new_database,
    run_as,
    start,
    stop,
)

from shop import database

ROOT = Path(__file__).parents[1]
SHOP = ROOT / "src" / "shop"


# --- Docker: pinned, and open only to this Mac


@pytest.fixture(scope="module")
def compose():
    """The settings as Docker itself understands them."""
    done = subprocess.run(
        ["docker", "compose", "config", "--format", "json"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)["services"]


def test_docker_runs_only_postgres_and_the_collector(compose):
    assert set(compose) == {"postgres", "collector"}


def test_images_are_pinned_by_digest(compose):
    for name, service in compose.items():
        assert re.search(r"@sha256:[0-9a-f]{64}$", service["image"]), name


def test_ports_are_open_only_to_this_mac(compose):
    for name, service in compose.items():
        assert service["ports"], name
        assert {port.get("host_ip") for port in service["ports"]} == {"127.0.0.1"}, name


def test_the_collector_accepts_telemetry():
    request = urllib.request.Request(
        "http://127.0.0.1:4318/v1/traces",
        data=b'{"resourceSpans": []}',
        headers={"Content-Type": "application/json"},
    )

    with urllib.request.urlopen(request, timeout=5) as answer:
        assert answer.status == 200


# --- Orders and Payments never import each other


def imported_names(code, package="shop"):
    """Every module the code could import, with relative imports written out."""
    names = set()
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, ast.Import):
            names |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            module = "." * node.level + (node.module or "")
            module = resolve_name(module, package) if node.level else module
            names |= {module} | {f"{module}.{alias.name}" for alias in node.names}
    return names


def imports(code, target, package="shop"):
    return any(
        name == target or name.startswith(f"{target}.")
        for name in imported_names(code, package)
    )


@pytest.mark.parametrize(
    "code",
    [
        "import shop.payments",
        "import shop.payments as harmless_name",
        "from shop import payments",
        "from shop.payments import app",
        "from . import payments",
        "from .payments import app",
        "def f():\n    from shop import payments",
    ],
)
def test_an_import_of_the_other_service_is_caught(code):
    assert imports(code, "shop.payments")


@pytest.mark.parametrize(
    "code", ["from shop import database", "import payments_sdk", "# shop.payments"]
)
def test_other_imports_are_not_flagged(code):
    assert not imports(code, "shop.payments")


def crossings(shop):
    """Files that reach a service they do not belong to.

    Shared files may import neither service, so they cannot be a way round the rule.
    """
    problems = []
    for path in sorted(shop.rglob("*.py")):
        parts = path.relative_to(shop).with_suffix("").parts
        package = ".".join(["shop", *parts[:-1]])
        code = path.read_text(encoding="utf-8")
        for service in SERVICES:
            if parts[0] != service and imports(code, f"shop.{service}", package):
                problems.append(f"{'/'.join(parts)} imports {service}")
    return problems


def test_the_services_never_import_each_other():
    assert {"orders.py", "payments.py"} <= {path.name for path in SHOP.glob("*.py")}

    assert crossings(SHOP) == []


@pytest.mark.parametrize(
    ("file", "code", "problem"),
    [
        ("orders.py", "from shop import payments", "orders imports payments"),
        ("payments.py", "from . import orders", "payments imports orders"),
        ("helpers.py", "from shop import payments", "helpers imports payments"),
        ("__init__.py", "from . import orders", "__init__ imports orders"),
        ("orders/api.py", "from .. import payments", "orders/api imports payments"),
        ("tools/a.py", "from ..orders import app", "tools/a imports orders"),
    ],
)
def test_a_crossing_is_found_in_any_file(tmp_path, file, code, problem):
    (tmp_path / file).parent.mkdir(exist_ok=True)
    (tmp_path / file).write_text(code)

    assert crossings(tmp_path) == [problem]


def test_a_service_may_import_its_own_files(tmp_path):
    (tmp_path / "orders").mkdir()
    (tmp_path / "orders" / "api.py").write_text("from shop.orders import checkout")

    assert crossings(tmp_path) == []


# --- The database: a fresh one for each test run, on the real server


@pytest.fixture(scope="module")
def empty_database(test_database):
    """No tables. The roles exist, because the server shares them."""
    with new_database() as address:
        yield address


@pytest.mark.parametrize("statement", ["SELECT", "INSERT", "UPDATE", "DELETE"])
def test_orders_cannot_touch_the_payments_ledger(test_database, statement):
    code = {
        "SELECT": "SELECT * FROM payments.ledger",
        "INSERT": "INSERT INTO payments.ledger DEFAULT VALUES",
        "UPDATE": "UPDATE payments.ledger SET created_at = now()",
        "DELETE": "DELETE FROM payments.ledger",
    }[statement]

    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        run_as(test_database, "orders_app", code)


def test_payments_cannot_read_orders(test_database):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        run_as(test_database, "payments_app", "SELECT * FROM orders.orders")


def test_each_service_can_use_its_own_table(test_database):
    # Without this, the tests above could pass because nobody can read anything.
    assert run_as(test_database, "orders_app", ADD_ORDER) == 1
    assert run_as(test_database, "orders_app", "SELECT * FROM orders.orders")

    add_charge = """
        INSERT INTO payments.ledger (operation_id, order_id, amount_minor, currency)
        VALUES (gen_random_uuid(), gen_random_uuid(), 100, 'INR')
    """
    assert run_as(test_database, "payments_app", add_charge) == 1
    assert run_as(test_database, "payments_app", "SELECT * FROM payments.ledger")


@pytest.mark.parametrize("role", SERVICES.values())
def test_service_roles_have_no_special_powers(test_database, role):
    powers = """
        SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls,
               EXISTS (SELECT FROM pg_auth_members WHERE member = pg_roles.oid)
        FROM pg_roles WHERE rolname = current_user
    """

    assert run_as(test_database, role, powers) == [(False,) * 6]


def snapshot(address):
    """Everything PostgreSQL would back up: structure, permissions, rows and roles."""
    name = psycopg.conninfo.conninfo_to_dict(address)["dbname"]
    text = ""
    for command in (["pg_dump", name], ["pg_dumpall", "--roles-only"]):
        done = subprocess.run(
            ["docker", "compose", "exec", "-T", "postgres", *command, "-U", "postgres"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        text += done.stdout
    # These two lines hold a new random key in every dump.
    return re.sub(r"^\\(un)?restrict .*$", "", text, flags=re.MULTILINE)


@pytest.mark.parametrize(
    ("change", "undo"),
    [
        (
            "ALTER TABLE orders.orders ALTER created_at SET DEFAULT 'epoch'",
            "ALTER TABLE orders.orders ALTER created_at SET DEFAULT now()",
        ),
        (
            "CREATE FUNCTION orders.f() RETURNS int LANGUAGE sql AS 'SELECT 1'",
            "DROP FUNCTION orders.f()",
        ),
        (
            """
            CREATE TRIGGER t BEFORE UPDATE ON orders.orders FOR EACH ROW
            EXECUTE FUNCTION suppress_redundant_updates_trigger()
            """,
            "DROP TRIGGER t ON orders.orders",
        ),
        ("CREATE TABLE public.new AS SELECT 1 AS n", "DROP TABLE public.new"),
        (
            "GRANT DELETE ON orders.orders TO orders_app",
            "REVOKE DELETE ON orders.orders FROM orders_app",
        ),
        (ADD_ORDER, "SELECT 1"),
    ],
    ids=["default", "function", "trigger", "table", "permission", "row"],
)
def test_the_snapshot_notices_every_kind_of_change(test_database, change, undo):
    # Without this, "changes nothing" could mean "changes nothing we looked at".
    before = snapshot(test_database)
    run_as(test_database, database.ADMIN, change)
    after = snapshot(test_database)
    run_as(test_database, database.ADMIN, undo)

    assert after != before


def test_applying_the_schema_twice_changes_nothing(test_database):
    run_as(test_database, database.ADMIN, ADD_ORDER)
    before = snapshot(test_database)

    database.apply_schema(test_database)

    assert snapshot(test_database) == before


def test_two_first_starts_at_the_same_time_both_work(test_database):
    """Roles belong to the whole server, so two databases can create them together."""
    role = f"test_{uuid.uuid4().hex}"
    schema = database.SCHEMA.read_text()
    block = schema[schema.index("DO $$") :].split("END $$;")[0] + "END $$;"
    block = block.replace("orders_app", role)
    assert f"CREATE ROLE {role}" in block

    with psycopg.connect(test_database, user=database.ADMIN) as first:
        try:
            first.execute(block)
            with ThreadPoolExecutor(1) as thread:
                second = thread.submit(run_as, test_database, database.ADMIN, block)
                time.sleep(0.5)
                assert not second.done()  # It waits for the first one.
                first.commit()
                second.result(timeout=5)
        finally:
            first.rollback()
            first.execute(f"DROP ROLE IF EXISTS {role}")


def test_the_schema_command_works(test_database):
    done = subprocess.run(
        [sys.executable, "-m", "shop.database"],
        check=False,
        env=os.environ | {"SHOP_DATABASE": test_database},
        capture_output=True,
        text=True,
    )

    assert (done.returncode, done.stderr) == (0, "")


# --- Two processes


def test_services_are_two_processes_each_with_its_own_role(test_database):
    started = {name: start(name, test_database) for name in SERVICES}
    try:
        for name, (process, url) in started.items():
            assert health(process, url) == (200, {"service": name, "database": "ok"})
        connected = run_as(
            test_database,
            database.ADMIN,
            """
            SELECT DISTINCT application_name, usename::text FROM pg_stat_activity
            WHERE datname = current_database() AND pid <> pg_backend_pid()
            """,
        )
    finally:
        stop(process for process, _ in list(started.values()))

    assert dict(connected) == SERVICES
    assert len(connected) == len(SERVICES)


@pytest.mark.parametrize("name", SERVICES)
def test_a_service_without_its_database_says_so(name):
    nowhere = f"host=127.0.0.1 port={free_port()} dbname=shop"
    process, url = start(name, nowhere)
    try:
        assert health(process, url) == (
            503,
            {"service": name, "database": "unavailable"},
        )
    finally:
        stop([process])


@pytest.mark.parametrize("name", SERVICES)
def test_a_service_without_its_tables_says_so(empty_database, name):
    process, url = start(name, empty_database)
    try:
        assert health(process, url) == (
            503,
            {"service": name, "database": "unavailable"},
        )
    finally:
        stop([process])


@pytest.mark.parametrize("name", SERVICES)
def test_a_cut_connection_is_replaced_without_a_false_alarm(test_database, name):
    healthy = (200, {"service": name, "database": "ok"})
    process, url = start(name, test_database)
    try:
        assert health(process, url) == healthy
        cut = run_as(
            test_database,
            database.ADMIN,
            f"""
            SELECT pg_terminate_backend(pid, 5000) FROM pg_stat_activity
            WHERE datname = current_database() AND application_name = '{name}'
            """,
        )
        assert cut  # Without this, the test could pass because nothing was cut.
        assert health(process, url) == healthy
    finally:
        stop([process])


def test_a_stuck_service_is_stopped_and_reported():
    # Otherwise it keeps running after the tests, and nobody notices.
    code = """
import signal, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
print("ready", flush=True)
time.sleep(60)
"""
    stuck = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE)
    with stuck:
        assert stuck.stdout.readline() == b"ready\n"
        try:
            with pytest.raises(AssertionError, match="did not stop"):
                stop([stuck], timeout=0.5)
            assert stuck.poll() is not None
        finally:
            stuck.kill()


# --- Replay does not need any of this


def test_replay_works_without_the_shop_dependencies():
    code = """
import sys
for name in ("fastapi", "uvicorn", "starlette", "psycopg", "psycopg_pool", "shop"):
    sys.modules[name] = None  # Python then refuses to import it.
from rootcase.cli import main
sys.exit(main())
"""
    done = subprocess.run(
        [sys.executable, "-c", code, "replay", "cases/case-001"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        encoding="utf-8",
    )

    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith("Case case-001")
