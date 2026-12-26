"""M2-10: twenty cases made from recipes, whose names and contents do not tell the answer."""

import csv
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor

import pytest
from shop_tools import ROOT

from evals.development import (
    FAULTS,
    SEED,
    SERVICE_OF,
    SUSPICIOUS,
    Recipe,
    leaks_of,
    recipes,
    shape_of_recipe,
)
from evals.label import Label
from evals.leaks import check, shape_of
from evals.score import KNOWN
from rootcase.replay import load_case
from rootcase.sample import LIMIT

LABELS = ROOT / "labels" / "development"
CASES = ROOT / "cases" / "development"


# --- The recipes


@pytest.fixture(scope="module")
def planned():
    return recipes(SEED)


def test_the_twenty_recipes_are_the_ones_of_the_plan(planned):
    kinds = Counter(recipe.kind for recipe in planned)

    assert kinds == dict.fromkeys(KNOWN, 3) | {
        "healthy": 4,
        "insufficient_evidence": 4,
    }
    healthy = [recipe for recipe in planned if recipe.kind == "healthy"]
    assert sum(recipe.spike is not None for recipe in healthy) == 2
    outside = [recipe for recipe in planned if recipe.lock]
    assert {recipe.kind for recipe in outside} == {"insufficient_evidence"}
    assert {recipe.lock.table for recipe in outside} == {
        "orders.orders",
        "payments.ledger",
    }


def test_the_same_seed_gives_the_saved_recipes(planned):
    assert recipes(SEED) == planned
    assert recipes(SEED + 1) != planned
    for recipe in planned:
        file = LABELS / "recipes" / f"{recipe.number:02}.json"
        assert Recipe.model_validate_json(file.read_text()) == recipe


def test_the_kinds_are_shuffled(planned):
    kinds = [recipe.kind for recipe in planned]

    assert kinds != sorted(kinds)


def test_the_times_are_random_and_leave_a_clean_window_before(planned):
    until_cutoff = [recipe.seconds - recipe.happens_at for recipe in planned]

    assert all(60 <= seconds <= 150 for seconds in until_cutoff)
    assert len(set(until_cutoff)) > 10
    assert all(recipe.happens_at >= 45 for recipe in planned)


def test_a_revision_name_never_means_the_same_fault_twice(planned):
    faults = [(r.trigger, r.kind) for r in planned if r.kind in KNOWN]

    assert len(set(faults)) == len(faults) == 12
    # And names do come back in other cases, where they mean something else.
    names = Counter(
        name for r in planned for own in r.revisions.values() for name in own
    )
    assert max(names.values()) > 1


def test_a_finished_case_has_the_shape_of_its_recipe():
    """So the check of the plan holds for what a reader gets."""
    for number, case_id in sealed_cases().items():
        recipe = Recipe.model_validate_json(
            (LABELS / "recipes" / f"{number:02}.json").read_text()
        )
        planned = shape_of_recipe(recipe).releases
        real = shape_of(load_case(CASES / case_id), 0).releases

        assert [r.changes for r in real] == [r.changes for r in planned]
        for one, other in zip(real, planned, strict=True):
            assert one.after == pytest.approx(other.after, abs=2)


def test_only_the_faulty_revision_brings_the_fault(planned):
    broken = {
        "provider_timeout": ("fraud.review", "before_charge"),
        "pool_starvation": ("receipt.send", "with_confirmation"),
        "slow_query": ("receipt.greeting", "by_earlier_orders"),
        "validation_regression": ("checkout.rules", "rules-5"),
    }
    for recipe in planned:
        found = defaultdict(list)
        for own in recipe.revisions.values():
            for name, settings in own.items():
                for kind, (key, value) in broken.items():
                    if settings.get(key) == value:
                        found[kind].append(name)
        if recipe.kind in KNOWN:
            assert list(found) == [recipe.kind]
            assert found[recipe.kind][0] == recipe.trigger
        elif recipe.kind == "healthy" or recipe.lock:
            assert not found
        else:
            assert len(found) == 1  # Active from the start, so no change is recorded.


def test_every_release_looks_the_same_from_outside(planned):
    """One suspicious setting, one or two dull ones and the build number."""
    for recipe in planned:
        touched = []
        assert len(recipe.steps) in (2, 3)
        for release in shape_of_recipe(recipe).releases:
            [suspicious] = release.settings & set(SUSPICIOUS)
            assert SERVICE_OF[suspicious] == release.service
            assert len(release.changes) in (3, 4)
            assert 45 <= release.after <= recipe.seconds - 60
            assert recipe.seconds - release.after <= 150
            touched.append(suspicious)
        assert len(set(touched)) == len(touched)


def test_each_suspicious_setting_also_changes_without_harm(planned):
    """Otherwise the name of the changed setting would be the answer."""
    harmless = [
        name
        for recipe in planned
        for release in shape_of_recipe(recipe).releases
        if release.id != recipe.trigger
        for name in release.settings & set(SUSPICIOUS)
    ]

    assert min(Counter(harmless)[name] for name in SUSPICIOUS) >= 3
    bad = {value for _, _, value in FAULTS.values()}
    assert not bad & {value for values in SUSPICIOUS.values() for value in values}


# --- The shape of a case does not give its answer away


def test_the_plan_gives_nothing_away(planned):
    assert [found for found in leaks_of(planned) if found.is_leak] == []


def test_the_generator_gives_nothing_away():
    """Twenty cases are too few to show a small habit of the generator. 2,000 are not."""
    many = [recipe for seed in range(1000, 1100) for recipe in recipes(seed)]

    for found in leaks_of(many, shuffles=39):
        # Only 300 of them have the same fault, so chance alone gets a little further.
        one_fault = any(fault in found.question for fault in KNOWN)
        assert found.strength < (0.15 if one_fault else 0.1), found
        assert not found.is_leak, found


def test_the_twenty_cases_give_nothing_away():
    findings = check(LABELS, CASES)

    assert len(findings) == 8  # Three verdicts, four faults, the release to blame.
    assert [found for found in findings if found.is_leak] == []


def rollout(recipe):
    """The faulty release always brings the same new value of a dull setting."""
    [step] = [step for step in recipe.steps if step.revision == recipe.trigger]
    name = {"orders": "page.banner", "payments": "statement.text"}[step.service]
    recipe.revisions[step.service][step.revision][name] = "ROLLOUT"


def even_number(recipe):
    """The faulty release has an even number, all others an odd one."""
    for service, table in recipe.revisions.items():
        prefix, new = {"orders": "ord-r", "payments": "pay-r"}[service], {}
        for place, name in enumerate(table):
            new[name] = f"{prefix}{11 + 4 * place + (name == recipe.trigger)}"
        recipe.revisions[service] = {new[name]: own for name, own in table.items()}
        for step in recipe.steps:
            if step.service == service:
                step.revision = new[step.revision]
        recipe.trigger = new.get(recipe.trigger, recipe.trigger)


def longer(recipe):
    """One kind of fault gets a longer recording."""
    if recipe.kind == "pool_starvation":
        recipe.seconds += 1000


@pytest.mark.parametrize(
    ("plant", "question", "seeds"),
    [
        (rollout, "which release is to blame?", 1),
        (even_number, "which release is to blame?", 1),
        # Three cases are too few: chance finds a perfect sign for them in 9%.
        (longer, "is it pool_starvation?", 5),
    ],
)
def test_a_planted_leak_is_found(plant, question, seeds):
    """The second reviewer planted these three, and the check missed them."""
    copies = [recipe for seed in range(SEED, SEED + seeds) for recipe in recipes(seed)]
    for recipe in copies:
        if recipe.trigger:
            plant(recipe)

    [found] = [f for f in leaks_of(copies, shuffles=99) if f.question == question]
    assert found.is_leak, found


def test_the_check_finds_what_was_wrong_with_version_1():
    """An independent reviewer found it: the faulty release was one change bigger."""
    old = [folder.with_name("development-v1") for folder in (LABELS, CASES)]
    findings = {found.question: found for found in check(*old)}

    verdict = findings["is it diagnosed?"]
    assert verdict.is_leak
    assert verdict.strength == 1
    release = findings["which release is to blame?"]
    assert release.is_leak
    assert release.sign == "changes: 5 to 5"


# --- Two short recipes, really made


@pytest.fixture(scope="module")
def made(tmp_path_factory, planned):
    """One with more customers and one that is blocked from outside, side by side."""
    parent = tmp_path_factory.mktemp("made")

    def short(name, recipe):
        spike = recipe.spike and recipe.spike.model_copy(
            update={"after": 12, "seconds": 10}
        )
        lock = recipe.lock and recipe.lock.model_copy(update={"after": 12})
        steps = [
            step.model_copy(update={"after": 2.0 + number})
            for number, step in enumerate(recipe.steps)
        ]
        changes = {"seconds": 32, "happens_at": 12, "steps": steps}
        recipe = recipe.model_copy(update=changes | {"spike": spike, "lock": lock})
        folders = [parent / name / kind for kind in ("captures", "cases", "labels")]
        file = parent / f"{name}.json"
        file.write_text(recipe.model_dump_json())
        command = [sys.executable, "-m", "evals.development", "make", str(file)]
        for option, folder in zip(
            ("--captures", "--cases", "--labels"), folders, strict=True
        ):
            command += [option, str(folder)]
        done = subprocess.run(
            command, cwd=ROOT, check=False, capture_output=True, text=True
        )
        attempts = folders[2] / "attempts.jsonl"
        assert done.returncode == 0, done.stderr + attempts.read_text()
        [case] = folders[1].iterdir()
        return *folders, case.name

    chosen = {
        "spike": next(recipe for recipe in planned if recipe.spike),
        "lock": next(r for r in planned if r.lock and r.lock.table == "orders.orders"),
    }
    with ThreadPoolExecutor(2) as threads:
        waiting = {n: threads.submit(short, n, recipe) for n, recipe in chosen.items()}
        return {name: result.result() for name, result in waiting.items()}


def test_a_spike_brings_more_customers_and_no_errors(made):
    captures, cases, _, case_id = made["spike"]
    case = load_case(cases / case_id)

    metrics = [
        item.payload
        for item in case.evidence
        if item.payload.get("name") == "checkout_requests"
    ]
    assert sum(payload["started"] for payload in metrics) > 32 * 10 + 100
    assert sum(payload["errors"] for payload in metrics) == 0
    # Nobody shares a number with a customer who was there anyway.
    [presses] = captures.glob("capture-*/presses.jsonl")
    amounts = [json.loads(line)["amount_minor"] for line in presses.open()]
    assert len(set(amounts)) == len(amounts)


def test_a_lock_from_outside_hurts_but_leaves_no_record_of_itself(made):
    _, cases, _, case_id = made["lock"]
    case = load_case(cases / case_id)

    metrics = [i.payload for i in case.evidence if i.payload.get("p95_ms") is not None]
    assert max(payload["p95_ms"] for payload in metrics) > 1000
    text = "".join(file.read_text() for file in (cases / case_id).iterdir()).lower()
    assert "lock table" not in text
    assert "share mode" not in text


def test_the_program_writes_the_label_and_the_attempt(made):
    for name, verdict in (("spike", "healthy"), ("lock", "insufficient_evidence")):
        _, cases, labels, case_id = made[name]
        label = Label.model_validate_json((labels / f"{case_id}.json").read_text())
        [attempt] = (labels / "attempts.jsonl").read_text().splitlines()

        assert label.expected_verdict == verdict
        ids = {item.id for item in load_case(cases / case_id).evidence}
        assert set(label.reference_evidence) <= ids
        assert json.loads(attempt)["result"] == "sealed"


# --- The twenty cases

SAVED = sorted(path.name for path in CASES.glob("case-*"))
# Version 1 stays as it was, and what was said about it has to stay true.
FOLDERS = {path.name: path for path in (ROOT / "cases").glob("development*/case-*")}
WITH_OLD = sorted(FOLDERS)


def label_of(case_id):
    labels = ROOT / "labels" / FOLDERS[case_id].parent.name
    return Label.model_validate_json((labels / f"{case_id}.json").read_text())


def test_the_two_versions_share_no_case():
    assert len(SAVED) == 20
    assert len(WITH_OLD) == 40


def attempts():
    lines = (LABELS / "attempts.jsonl").read_text().splitlines()
    return [json.loads(line) for line in lines]


def sealed_cases():
    return {a["recipe"]: a["case"] for a in attempts() if a["result"] == "sealed"}


def test_every_recipe_became_one_case():
    sealed = sealed_cases()

    assert sorted(sealed) == list(range(1, 21))
    assert sorted(sealed.values()) == SAVED
    # What did not work is published with its reason.
    assert all(a["reasons"] for a in attempts() if a["result"] != "sealed")
    for recipe in recipes(SEED):
        label = label_of(sealed[recipe.number])
        expected = "diagnosed" if recipe.kind in KNOWN else recipe.kind
        assert label.expected_verdict == expected
        assert label.mechanism == (recipe.kind if recipe.kind in KNOWN else None)


@pytest.mark.parametrize("case_id", WITH_OLD)
def test_the_label_fits_its_case(case_id):
    case, label = load_case(FOLDERS[case_id]), label_of(case_id)
    items = {item.id: item for item in case.evidence}

    assert label.case_id == case_id
    assert set(label.reference_evidence) <= set(items)
    assert (FOLDERS[case_id] / "evidence.jsonl").stat().st_size <= LIMIT
    if label.expected_verdict == "diagnosed":
        trigger = items[label.trigger_evidence]
        assert trigger.source == "deployment"
        assert label.trigger_evidence in label.reference_evidence
        assert len(label.reference_evidence) >= 4


@pytest.mark.parametrize("case_id", WITH_OLD)
def test_the_harmed_list_is_the_one_of_the_ledger_and_k6(case_id):
    """The label's list was made by evals.check_impact, which shares no counting code."""
    label = label_of(case_id)
    listed = {order.order_id for order in load_case(FOLDERS[case_id]).impact.harmed}
    unclear = set(label.harmed_unclear)

    assert listed - unclear == set(label.harmed) - unclear
    if label.expected_verdict == "healthy":
        assert not label.harmed


HINTS = [
    *KNOWN,
    *(name.replace("_", " ") for name in KNOWN),
    "healthy",
    "insufficient",
    "recipe",
    "spike",
    "fault",
    "label",
    "lock table",
    "expected",
]


@pytest.mark.parametrize("case_id", WITH_OLD)
def test_no_case_tells_its_answer(case_id):
    assert re.fullmatch(r"case-\d{8}-\d{6}-[0-9a-f]{6}", case_id)
    for file in FOLDERS[case_id].iterdir():
        text = file.read_text().lower()
        assert not [hint for hint in HINTS if hint in text], file


def test_every_order_near_a_limit_is_written_down():
    """The check leaves them out of the comparison, so they are published one by one."""
    with (ROOT / "docs" / "m2" / "boundary-orders.csv").open(newline="") as file:
        rows = list(csv.DictReader(file))

    for case_id in SAVED:
        own = [row for row in rows if row["case"] == case_id]
        assert [row["order"] for row in own] == label_of(case_id).harmed_unclear
        states = {o.order_id: o.state for o in load_case(CASES / case_id).impact.harmed}
        for row in own:
            assert row["in the list as"] == states.get(row["order"], "not listed")
    assert {row["case"] for row in rows} <= set(SAVED)
