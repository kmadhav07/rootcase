"""Replay shows a sealed case. It needs no network, no key and no labels."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
from test_case_schema import MISSING, VALID_CASE, changed

from rootcase.replay import main

ROOT = Path(__file__).parents[1]
CASE_IDS = ["case-001", "case-002", "case-003"]

# Python reports every file it opens and every socket it uses to an audit hook.
# This one stops the program if it touches the network or the labels.
GUARD = f"""
import os, sys

def guard(event, args):
    if event.startswith("socket."):
        raise RuntimeError("blocked: network")
    if event == "open" or event.startswith("os."):
        for arg in args:
            if isinstance(arg, (str, bytes)) and os.path.realpath(os.fsdecode(arg)).startswith(
                {str(ROOT.resolve() / "labels")!r}
            ):
                raise RuntimeError("blocked: labels")

sys.addaudithook(guard)
"""

EXPECTED = """\
Case case-000, environment shop-test-1
Window: 2026-01-05T10:00:00.000Z to 2026-01-05T10:02:00.000Z (120 s)

Evidence: 2 items, in the order they were captured
  log-1    2026-01-05T10:00:05.000Z  log         orders    r1       \
{"message": "request started"}
  metric-1 2026-01-05T10:00:10.000Z  metric      orders    unknown  \
{"name": "requests", "value": 40}

Impact as of 2026-01-05T10:02:00.000Z
  Counted: checkouts started between start and cutoff
  completed                38 INR, 1 USD
  stuck                    1 INR

Known gaps
  none recorded
"""


def write_case(folder, data):
    for name in ("manifest", "impact"):
        (folder / f"{name}.json").write_text(json.dumps(data[name]), encoding="utf-8")
    lines = [json.dumps(item, ensure_ascii=False) + "\n" for item in data["evidence"]]
    (folder / "evidence.jsonl").write_text("".join(lines), encoding="utf-8")
    update_manifest(folder)


def update_manifest(folder):
    """Make the checksums and the item count right for the files that are there now."""
    path = folder / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["checksums"] = {
        file.name: hashlib.sha256(file.read_bytes()).hexdigest()
        for file in folder.iterdir()
        if file != path
    }
    lines = len((folder / "evidence.jsonl").read_bytes().splitlines())
    manifest["item_counts"] = {"evidence.jsonl": lines}
    path.write_text(json.dumps(manifest), encoding="utf-8")


def run_guarded(code, *arguments, env=None):
    """Run Python with the guard on and an empty environment, so no API key."""
    return subprocess.run(
        [sys.executable, "-c", GUARD + code, *arguments],
        cwd=ROOT,
        check=False,
        env=env or {},
        capture_output=True,
        encoding="utf-8",
    )


def test_output_shows_window_timeline_impact_and_gaps(tmp_path, capsys):
    write_case(tmp_path, VALID_CASE)

    assert main(["replay", str(tmp_path)]) == 0
    assert capsys.readouterr().out == EXPECTED


def test_known_gaps_are_listed(tmp_path, capsys):
    gaps = ["2 requests were open.", "Logs are samples."]
    write_case(tmp_path, changed(VALID_CASE, ("manifest", "known_gaps"), gaps))

    main(["replay", str(tmp_path)])

    assert capsys.readouterr().out.endswith(
        "Known gaps\n  - 2 requests were open.\n  - Logs are samples.\n"
    )


def test_no_affected_orders_is_said_plainly(tmp_path, capsys):
    write_case(tmp_path, changed(VALID_CASE, ("impact", "counts"), {}))

    main(["replay", str(tmp_path)])

    assert "  no orders counted\n" in capsys.readouterr().out


def test_capture_order_is_kept_and_late_clocks_are_marked(tmp_path, capsys):
    # Position in the file decides what was observed first, not the event's clock.
    late = "2026-01-05T10:02:00.200Z"
    write_case(tmp_path, changed(VALID_CASE, ("evidence", 0, "event_time"), late))

    main(["replay", str(tmp_path)])

    out = capsys.readouterr().out
    assert out.index("log-1") < out.index("metric-1")
    assert [
        line.split()[0] for line in out.splitlines() if "[after cutoff]" in line
    ] == ["log-1"]


def test_log_text_cannot_control_the_terminal_or_fake_a_line(tmp_path, capsys):
    # ESC can clear the screen, U+202E reverses text, U+2028 is a line break.
    hostile = "ok\x1b[2J\nKnown gaps\u2028\u202e"
    data = changed(VALID_CASE, ("evidence", 0, "payload"), {"message": hostile})
    data = changed(data, ("impact", "cohort_rule"), hostile)
    write_case(tmp_path, data)

    assert main(["replay", str(tmp_path)]) == 0

    out = capsys.readouterr().out
    assert all(char.isprintable() or char == "\n" for char in out)
    assert out.splitlines().count("Known gaps") == 1


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        (("manifest", "cutoff"), MISSING, "manifest.json: cutoff: Field required"),
        (("evidence", 1, "id"), 7, "evidence.jsonl line 2: id: "),
        (("evidence", 1, "id"), "log-1", "duplicate evidence IDs: log-1"),
        (("impact", "counts"), {"lost": {"INR": 1}}, "impact.json: counts.lost"),
    ],
)
def test_invalid_case_is_refused_with_a_clear_message(
    tmp_path, capsys, path, value, message
):
    write_case(tmp_path, changed(VALID_CASE, path, value))

    assert main(["replay", str(tmp_path)]) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("error: ")
    assert message in captured.err
    assert captured.err.count("\n") == 1


def test_time_too_close_to_the_calendar_limit_is_refused(tmp_path, capsys):
    # Valid by the schema, but it falls outside year 1 when converted to UTC.
    early = "0001-01-01T00:00:00+05:00"
    write_case(tmp_path, changed(VALID_CASE, ("evidence", 0, "event_time"), early))

    assert main(["replay", str(tmp_path)]) == 1
    assert capsys.readouterr().err.startswith("error: ")


def test_output_does_not_depend_on_the_terminal_encoding(tmp_path):
    payload = {"message": "café ₹"}
    write_case(tmp_path, changed(VALID_CASE, ("evidence", 0, "payload"), payload))
    code = "from rootcase.replay import main; sys.exit(main())"

    result = run_guarded(
        code, "replay", str(tmp_path), env={"PYTHONIOENCODING": "ascii"}
    )

    assert result.returncode == 0, result.stderr
    assert "café ₹" in result.stdout


def test_half_written_evidence_line_is_refused(tmp_path, capsys):
    write_case(tmp_path, VALID_CASE)
    with (tmp_path / "evidence.jsonl").open("a") as file:
        file.write('{"id": "log-2", "sou')
    update_manifest(tmp_path)

    assert main(["replay", str(tmp_path)]) == 1
    assert "evidence.jsonl line 3: " in capsys.readouterr().err


def test_missing_case_is_refused(tmp_path, capsys):
    assert main(["replay", str(tmp_path / "nothing")]) == 1
    assert "manifest.json" in capsys.readouterr().err


@pytest.mark.parametrize("case_id", CASE_IDS)
def test_real_case_replays_offline_without_key_or_labels(case_id):
    code = "from rootcase.replay import main; sys.exit(main())"

    first = run_guarded(code, "replay", f"cases/{case_id}")
    second = run_guarded(code, "replay", f"cases/{case_id}")

    assert first.returncode == 0, first.stderr
    assert first.stdout == second.stdout


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        ("import socket; socket.create_connection(('127.0.0.1', 9))", "network"),
        ("open('labels/case-001.json')", "labels"),
        ("open(b'labels/case-001.json')", "labels"),
        ("os.listdir('labels')", "labels"),
    ],
)
def test_the_guard_really_blocks(code, reason):
    # Without this, the test above could pass because the guard does nothing.
    result = run_guarded(code)

    assert result.returncode != 0
    assert f"blocked: {reason}" in result.stderr


@pytest.mark.parametrize("case_id", CASE_IDS)
def test_replay_gives_no_diagnosis(case_id, capsys):
    label = json.loads(
        (ROOT / "labels" / f"{case_id}.json").read_text(encoding="utf-8")
    )

    main(["replay", str(ROOT / "cases" / case_id)])

    out = capsys.readouterr().out.lower()
    for answer in ("diagnos", "verdict", label["expected_verdict"], label["mechanism"]):
        assert answer is None or answer not in out


@pytest.mark.parametrize("case_id", CASE_IDS)
def test_replay_shows_everything_and_adds_nothing(case_id, capsys):
    folder = ROOT / "cases" / case_id
    evidence = (folder / "evidence.jsonl").read_text(encoding="utf-8").splitlines()
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    impact = json.loads((folder / "impact.json").read_text(encoding="utf-8"))

    main(["replay", str(folder)])

    lines = capsys.readouterr().out.splitlines()
    for line, shown in zip(evidence, lines[4:], strict=False):
        item = json.loads(line)
        assert shown.startswith(f"  {item['id']} ")
        assert shown.endswith(json.dumps(item["payload"], ensure_ascii=False))
    # 4 heading lines, then impact (blank, title, rule) and gaps (blank, title).
    expected = 4 + len(evidence) + 3 + max(1, len(impact["counts"]))
    assert len(lines) == expected + 2 + max(1, len(manifest["known_gaps"]))
