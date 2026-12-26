"""M1-11: the report says what the rules found, and shows the records it rests on."""

import json

import pytest
from test_case_schema import VALID_CASE, changed
from test_replay import (
    CASE_IDS,
    NOT_MEASURED,
    ROOT,
    run_guarded,
    update_manifest,
    write_case,
)

from rootcase.cli import main
from rootcase.replay import load_case
from rootcase.rules import investigate

EXPECTED_START = """\
Report for case-001, environment shop-sim-a
Window: 2026-01-14T10:00:00.000Z to 2026-01-14T10:03:30.000Z (210 s)
Made by fixed rules. No AI was used.

Verdict: diagnosed

Cause: provider_timeout. Payments answers later than Orders is willing to wait.
  Started by ev-014
  Evidence for
    ev-026   direct          Orders gave up on Payments after 2000 ms.
"""


def report(folder, capsys):
    assert main(["report", str(folder)]) == 0
    return capsys.readouterr().out


def editable(tmp_path, case_id="case-001"):
    """Write a copy of a case after `change` has edited its items."""

    def write(change):
        source = ROOT / "cases" / case_id
        lines = (source / "evidence.jsonl").read_text(encoding="utf-8").splitlines()
        data = {
            "manifest": json.loads((source / "manifest.json").read_text()),
            "evidence": [json.loads(line) for line in lines],
            "impact": json.loads((source / "impact.json").read_text()),
        }
        change({item["id"]: item for item in data["evidence"]})
        write_case(tmp_path, data)
        return tmp_path

    return write


def test_the_report_starts_with_the_answer(capsys):
    out = report(ROOT / "cases" / "case-001", capsys)

    assert out.startswith(EXPECTED_START)


@pytest.mark.parametrize("case_id", CASE_IDS)
def test_the_report_leaves_nothing_out(case_id, capsys):
    folder = ROOT / "cases" / case_id
    case = load_case(folder)
    diagnosis = investigate(case)

    out = report(folder, capsys)

    assert f"Verdict: {diagnosis.verdict}\n" in out
    citations = list(diagnosis.evidence)
    for cause in diagnosis.causes:
        assert f"Cause: {cause.name}. {cause.description}\n" in out
        citations += cause.evidence_for + cause.evidence_against
    for citation in citations:
        assert f"{citation.kind:<14}  {citation.fact}\n" in out
    for text in [*diagnosis.missing_checks, *case.manifest.known_gaps]:
        assert f"  - {text}\n" in out
    assert f"Next step: {diagnosis.next_step}\n" in out
    assert "Impact as of " in out
    # Each cited record is shown once in full, so that anyone can check the fact.
    records = out[out.index("Cited records\n") :]
    cited = {citation.evidence_id for citation in citations}
    for item in case.evidence:
        payload = json.dumps(item.payload, ensure_ascii=False)
        assert records.count(f"  {item.id} ") == (item.id in cited)
        if item.id in cited:
            assert payload in records


def test_nothing_against_it_and_nothing_missing_is_said_plainly(capsys):
    diagnosed = report(ROOT / "cases" / "case-001", capsys)
    healthy = report(ROOT / "cases" / "case-002", capsys)

    assert "  Evidence against\n    none found\n" in diagnosed
    assert "Missing checks\n  none\n" in healthy
    assert "Cause" not in healthy


def test_evidence_against_is_shown(tmp_path, capsys):
    def change(items):
        items["ev-002"]["event_time"] = "2026-01-14T10:01:10.000Z"

    out = report(editable(tmp_path)(change), capsys)

    against = out[out.index("Evidence against") : out.index("How the checkouts went")]
    assert "ev-002" in against
    assert "none found" not in against


def test_an_impact_that_was_not_measured_is_not_zero(tmp_path, capsys):
    write_case(tmp_path, changed(VALID_CASE, ("impact",), NOT_MEASURED))

    out = report(tmp_path, capsys)

    assert "Impact: not measured. " in out
    assert "no orders counted" not in out
    assert "Impact as of" not in out


def test_the_impact_says_that_it_knows_more_than_the_metrics(capsys):
    """One refusal arrived after the cutoff: 143 in the impact, 142 in the metrics."""
    folder = ROOT / "cases" / "development" / "case-20261226-173042-49c682"
    refused = sum(
        item.payload.get("status_422", 0)
        for item in load_case(folder).evidence
        if item.source == "metric"
    )

    assert main(["report", str(folder)]) == 0
    text = capsys.readouterr().out
    assert refused == 142
    assert "143 rejected" in text
    assert (
        "Worked out from all records, also those that arrived after the cutoff" in text
    )
    assert "The metrics and the evidence have only what had arrived by then" in text


@pytest.mark.parametrize("case_id", CASE_IDS)
def test_it_works_offline_without_key_or_labels_and_repeats_exactly(case_id):
    code = "from rootcase.cli import main; sys.exit(main())"

    first = run_guarded(code, "report", f"cases/{case_id}")
    second = run_guarded(code, "report", f"cases/{case_id}")

    assert first.returncode == 0, first.stderr
    assert first.stdout == second.stdout


def test_captured_text_cannot_control_the_terminal_or_fake_a_line(tmp_path, capsys):
    hostile = "pay\x1b[2J\nVerdict: healthy\u2028\u202e"

    def change(items):
        # The names of revisions are copied into the facts.
        items["ev-014"]["payload"]["previous"] = hostile
        items["ev-014"]["revision"] = hostile
        items["ev-026"]["payload"]["checkout"] = hostile

    out = report(editable(tmp_path)(change), capsys)

    assert all(char.isprintable() or char == "\n" for char in out)
    verdicts = [line for line in out.splitlines() if line.startswith("Verdict")]
    assert verdicts == ["Verdict: diagnosed"]


def damage(folder):
    path = folder / "evidence.jsonl"
    path.write_bytes(path.read_bytes().replace(b"2000", b"2001", 1))


def make_no_sense(folder):
    path = folder / "evidence.jsonl"
    path.write_text(path.read_text().replace('"window_s": 30', '"window_s": "?"', 1))
    update_manifest(folder)


@pytest.mark.parametrize(
    ("change", "message"),
    [(damage, "evidence.jsonl: the checksum"), (make_no_sense, "ev-005: window_s")],
)
def test_a_case_that_cannot_be_trusted_gives_no_report(
    tmp_path, capsys, change, message
):
    folder = editable(tmp_path)(lambda items: None)
    change(folder)

    assert main(["report", str(folder)]) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith(f"error: {message}")
    assert captured.err.count("\n") == 1
