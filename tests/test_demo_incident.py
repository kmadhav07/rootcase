"""M2-07: the main demo incident. A bug in a patch, slow payments, and double charges."""

import json
import os
import subprocess
import sys
from collections import Counter
from datetime import datetime

import pytest
from shop_tools import ROOT

from evals.check_impact import compare
from evals.incident import BUGS, patched_shop
from rootcase.replay import load_case
from rootcase.sample import LIMIT

BUG = "fresh_payment_id"
RELEASE_AT, SLOW_AT, SECONDS = 5, 11, 40


@pytest.fixture(scope="module")
def patched(tmp_path_factory):
    return patched_shop(BUG, tmp_path_factory.mktemp("patched"))


# --- The patch


def code_of(folder):
    return {path.name: path.read_text() for path in (folder / "shop").glob("*.py")}


def test_the_patch_is_small_and_changes_only_a_copy(patched):
    normal, copy = code_of(ROOT / "src"), code_of(patched)

    changed = {name for name in normal if normal[name] != copy[name]}
    assert changed == {"orders.py", "revisions.py"}
    before = set(normal["orders.py"].splitlines())
    new = [line for line in copy["orders.py"].splitlines() if line not in before]
    assert 0 < len(new) <= 5


def test_the_normal_shop_does_not_contain_the_bug(patched):
    normal = "".join(code_of(ROOT / "src").values())
    lines = (BUGS / BUG / "change.patch").read_text().splitlines()
    added = [line[1:] for line in lines if line[:1] == "+" and line[:3] != "+++"]

    code = [line for line in added if "payment" in line]
    assert code
    assert not any(line in normal for line in code)
    assert "ord-r6" not in normal


def test_a_patch_that_does_not_fit_is_an_error(patched, tmp_path):
    with pytest.raises(subprocess.CalledProcessError):
        patched_shop(BUG, tmp_path, source=patched)  # It has the patch already.


def test_the_hidden_test_tells_the_two_apart(patched):
    def run(source):
        return subprocess.Popen(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
            + [str(BUGS / BUG / "hidden_test.py")],
            cwd=ROOT,
            env=os.environ | {"PYTHONPATH": f"{source}:{ROOT / 'tests'}"},
            stdout=subprocess.PIPE,
            text=True,
        )

    normal, copy = run(ROOT / "src"), run(patched)

    out = normal.communicate(timeout=60)[0]
    assert normal.returncode == 0, out
    out = copy.communicate(timeout=60)[0]
    assert copy.returncode == 1, out  # 1 means that a test failed, not that it broke.
    assert "different payment IDs" in out


# --- The whole incident


@pytest.fixture(scope="module")
def incident(tmp_path_factory):
    parent = tmp_path_factory.mktemp("incident")
    captures, cases = parent / "captures", parent / "cases"
    options = f"--seconds {SECONDS} --release-at {RELEASE_AT} --slow-at {SLOW_AT}"
    done = subprocess.run(
        [sys.executable, "-m", "evals.incident", BUG, *options.split()]
        + ["--folder", str(captures)],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    [capture] = captures.iterdir()
    done = subprocess.run(
        [sys.executable, "-m", "rootcase.seal", str(capture), "--to", str(cases)],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    [case] = cases.iterdir()
    return capture, case


def rows(capture, name):
    return [
        json.loads(line)
        for line in (capture / f"{name}.jsonl").read_text().splitlines()
    ]


def seconds(text):
    return datetime.fromisoformat(text).timestamp()


def test_the_release_restarted_orders_without_losing_a_request(incident):
    capture, _ = incident
    facts = json.loads((capture / "capture.json").read_text())
    release = seconds(facts["start"]) + RELEASE_AT
    slow = seconds(facts["start"]) + SLOW_AT

    # Sealing has checked already that both runs are complete, and every request is there.
    services = Counter(run["service"] for run in facts["runs"])
    assert services == {"orders": 2, "payments": 1}
    during = [
        press["status"]
        for press in rows(capture, "presses")
        if release - 1 < press["began"] < slow - 1
    ]
    assert len(during) > 40
    assert set(during) <= {201, 402}


def test_the_deployment_is_in_the_evidence_but_does_not_name_the_fault(incident):
    _, folder = incident
    case = load_case(folder)

    [release] = [
        item
        for item in case.evidence
        if item.source == "deployment" and item.revision == "ord-r6"
    ]
    assert release.payload["previous"] == "ord-r2"
    assert len(release.payload["diff"]) >= 3
    assert any(line.startswith("code.build: ") for line in release.payload["diff"])
    text = json.dumps(release.payload).lower()
    for hint in ("payment", "retry", "operation", "fresh", "twice", "bug", "idempot"):
        assert hint not in text


def test_customers_who_tried_again_were_charged_twice(incident):
    capture, _ = incident
    charges = Counter(row["order_id"] for row in rows(capture, "ledger"))
    presses = Counter(press["amount_minor"] for press in rows(capture, "presses"))
    amounts = {row["order_id"]: row["amount_minor"] for row in rows(capture, "orders")}

    twice = {order for order, count in charges.items() if count > 1}
    assert len(twice) > 20
    assert all(presses[amounts[order]] > 1 for order in twice)


def test_the_counter_lists_exactly_those_orders(incident):
    capture, folder = incident
    impact = load_case(folder).impact
    cutoff = seconds(json.loads((capture / "capture.json").read_text())["cutoff"])
    charged = Counter(
        row["order_id"]
        for row in rows(capture, "ledger")
        if seconds(row["at"]) <= cutoff
    )

    listed = {o.order_id for o in impact.harmed if o.state == "needs_reconciliation"}

    assert listed == {order for order, count in charged.items() if count > 1}
    assert len(listed) > 10
    assert compare(capture, impact).differences == []


def test_the_small_case_still_shows_both_charges_of_one_order(incident):
    _, folder = incident
    operations = {}
    for item in load_case(folder).evidence:
        if item.payload.get("message") == "charge charged":
            own = operations.setdefault(item.payload["order"], set())
            own.add(item.payload["operation"])

    assert (folder / "evidence.jsonl").stat().st_size <= LIMIT
    assert any(len(own) > 1 for own in operations.values())


def test_the_case_does_not_contain_the_answer(incident):
    _, folder = incident
    assert json.loads((folder / "manifest.json").read_text())["schema_version"] == 2
    text = "".join(file.read_text() for file in folder.iterdir()).lower()

    for hint in (BUG, "hidden_test", "change.patch", "patched", "idempot", "twice"):
        assert hint not in text
