"""M2-13: an AI method sees only what could be known at the cutoff.

The impact is worked out from all records, also from those that arrived later. That is
right for the report and wrong for an investigator.
"""

import json
import shutil

import pytest
from llm_quota import run
from llm_trial import trial
from test_llm_quota import FINAL
from test_llm_trial import KEY, ROOT, FakeGroq, reply, tool_call
from test_sealing import Capture

from rootcase.known import as_known_at_cutoff
from rootcase.replay import load_case
from rootcase.rules import investigate
from rootcase.seal import seal

SEALED = sorted((ROOT / "cases").glob("development*/case-*"))
HINDSIGHT = ("arrived too late", "never sent by the load generator")


PROGRAMS = {"trial": trial, "quota": run}  # Every program that asks a model.


def everything_sent(program, case, method):
    """All that leaves the computer when a model asks for every tool."""
    calls = [reply(tool_call(name)) for name in run.tools.TOOLS]
    fake = FakeGroq(*(calls if method == "tools" else []), FINAL)
    program.investigate(case, method, trial.Client(fake, lambda seconds: None, KEY))
    return json.dumps(fake.sent)


@pytest.mark.parametrize("folder", SEALED, ids=lambda f: f"{f.parent.name}-{f.name}")
def test_later_knowledge_is_withheld_and_the_evidence_stays(folder):
    case = load_case(folder)
    known = as_known_at_cutoff(case)

    assert known.impact.status == "not_measured"
    assert known.evidence == case.evidence
    withheld = [
        g for g in case.manifest.known_gaps if g not in known.manifest.known_gaps
    ]
    assert len(withheld) == 2  # In each of these cases, one of both kinds.
    assert all(any(words in gap for words in HINDSIGHT) for gap in withheld)
    assert investigate(known) == investigate(case)  # The rules never used it.


def test_a_new_kind_of_gap_is_withheld_until_someone_allows_it():
    case = load_case(SEALED[0])
    gaps = [*case.manifest.known_gaps, "12 customers complained the next day."]
    manifest = case.manifest.model_copy(update={"known_gaps": gaps})

    known = as_known_at_cutoff(case.model_copy(update={"manifest": manifest}))

    assert "complained" not in str(known.manifest.known_gaps)


def test_nothing_can_be_added_to_an_allowed_note():
    case = load_case(SEALED[0])
    longer = [f"{gap} 12 customers complained." for gap in case.manifest.known_gaps]
    longer += [f"12 customers complained. {gap}" for gap in case.manifest.known_gaps]
    manifest = case.manifest.model_copy(update={"known_gaps": longer})

    known = as_known_at_cutoff(case.model_copy(update={"manifest": manifest}))

    assert known.manifest.known_gaps == []


def test_a_sealed_case_without_an_impact_loses_the_later_notes_too():
    case = load_case(SEALED[0])
    known = as_known_at_cutoff(case)
    unmeasured = known.model_copy(update={"manifest": case.manifest})

    assert as_known_at_cutoff(unmeasured) == known


def test_a_handwritten_case_has_no_later_records_and_stays_as_it_is():
    case = load_case(ROOT / "cases" / "case-001")
    assert as_known_at_cutoff(case) == case


def two_futures(folder):
    """The same first 45 seconds. In one future, a late record shows an error."""
    cases = []
    for name, late_status in (("quiet", 201), ("failed", 503)):
        capture = Capture(folder / name)
        capture.checkout(1, "a")
        capture.start_checkout(40, "b")
        capture.log(40, "order saved", trace="b", order="order-1")
        order = {"order_id": "order-1", "amount_minor": 1999, "currency": "USD"}
        capture.tables["orders"].append(order)
        history = {"order_id": "order-1", "state": "pending"}
        history |= {"since": "2026-01-01T00:00:40Z"}
        capture.tables["history"].append(history)
        capture.cut()
        capture.span(40, 2000, "POST /checkout", trace="b", status=late_status)
        cases.append(load_case(seal(capture.save(), folder / f"{name}-cases")))
    return cases


@pytest.mark.parametrize("program", PROGRAMS.values(), ids=PROGRAMS)
@pytest.mark.parametrize("method", ["single", "tools"])
def test_two_different_futures_look_the_same_to_a_model(tmp_path, program, method):
    quiet, failed = two_futures(tmp_path)
    assert quiet.impact.counts != failed.impact.counts  # The report may know this.
    assert as_known_at_cutoff(quiet) == as_known_at_cutoff(failed)
    first, second = (everything_sent(program, case, method) for case in (quiet, failed))
    assert first == second


@pytest.mark.parametrize("program", PROGRAMS.values(), ids=PROGRAMS)
@pytest.mark.parametrize("method", ["single", "tools"])
def test_no_harmed_count_is_sent(program, method):
    sent = everything_sent(program, load_case(SEALED[0]), method)

    assert "not_measured" in sent
    assert not any(words in sent for words in ("not_confirmed_saved", *HINDSIGHT))


def test_runs_with_and_without_later_knowledge_are_never_mixed(tmp_path):
    """The saved runs of M2-12 had the impact. New ones may not join them."""
    names = tmp_path / "order.txt"
    names.write_text("case-20261226-131329-786ab8\n")
    old = "case-20261226-131329-786ab8-single.json"
    runs = tmp_path / "runs"
    runs.mkdir()
    shutil.copy(ROOT / "docs" / "m2" / "quota" / "runs" / old, runs)
    fake = FakeGroq(FINAL)

    with pytest.raises(ValueError, match="later knowledge"):
        run.run(names, runs, fake)
    assert fake.sent == []
