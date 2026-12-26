"""M1-09: a case that is not exactly as it was sealed is refused.

Checksums catch damage. They do not stop someone who changes the manifest too.
"""

import hashlib
import json
import shutil

import pytest
from test_case_schema import VALID_CASE, VALID_V2, changed
from test_replay import CASE_IDS, ROOT, update_manifest, write_case

from rootcase.cli import main

# The replay output at the end of M0, before anything checked the checksums.
OUTPUT_AT_M0 = {
    "case-001": "e6c831fdd08b319a0fad4a408a35207e47a89a24d1c97a3cab1a036bda5d10d6",
    "case-002": "bece831e151de66a0731a3b986ad32f90ecdeea1be182322bbd8da59c26efb91",
    "case-003": "1e1d8f68c9b44306d41bb24193f2f75cd02dc823685b5d308eebaaed9d74bdf4",
}


@pytest.fixture(params=[VALID_CASE, VALID_V2], ids=["v1", "v2"])
def folder(tmp_path, request):
    folder = tmp_path / "case-000"
    folder.mkdir()
    write_case(folder, request.param)
    return folder


def assert_refused(folder, capsys, *words):
    assert main(["replay", str(folder)]) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("error: ")
    assert captured.err.count("\n") == 1
    for word in words:
        assert word in captured.err


def test_an_undamaged_case_is_accepted(folder):
    # Without this, every test below could pass for the wrong reason.
    assert main(["replay", str(folder)]) == 0


@pytest.mark.parametrize("case_id", CASE_IDS)
def test_the_three_m0_cases_replay_as_before(case_id, capsys):
    assert main(["replay", str(ROOT / "cases" / case_id)]) == 0

    output = capsys.readouterr().out.encode()
    assert hashlib.sha256(output).hexdigest() == OUTPUT_AT_M0[case_id]


# --- Changed bytes


@pytest.mark.parametrize("name", ["evidence.jsonl", "impact.json"])
def test_any_changed_byte_is_refused(folder, capsys, name):
    path = folder / name
    whole = path.read_bytes()

    for position in range(len(whole)):
        damaged = bytearray(whole)
        damaged[position] ^= 1
        path.write_bytes(damaged)
        assert_refused(folder, capsys, name, "checksum")


@pytest.mark.parametrize("name", ["evidence.jsonl", "impact.json"])
@pytest.mark.parametrize("change", [lambda data: data[:-1], lambda data: data + b"\n"])
def test_a_shorter_or_longer_file_is_refused(folder, capsys, name, change):
    path = folder / name
    path.write_bytes(change(path.read_bytes()))

    assert_refused(folder, capsys, name, "checksum")


def test_a_damaged_real_case_is_refused(tmp_path, capsys):
    folder = tmp_path / "case-001"
    shutil.copytree(ROOT / "cases" / "case-001", folder)
    path = folder / "evidence.jsonl"
    path.write_bytes(path.read_bytes().replace(b"ev-001", b"ev-901", 1))

    assert_refused(folder, capsys, "evidence.jsonl", "checksum")


# --- Files


@pytest.mark.parametrize("name", ["manifest.json", "evidence.jsonl", "impact.json"])
def test_a_missing_file_is_refused(folder, capsys, name):
    (folder / name).unlink()

    assert_refused(folder, capsys, name)


@pytest.mark.parametrize("name", ["notes.txt", ".hidden", "Impact.json.bak"])
def test_an_extra_file_is_refused(folder, capsys, name):
    (folder / name).write_text("the answer")

    assert_refused(folder, capsys, name)


def test_an_extra_folder_is_refused(folder, capsys):
    (folder / "more").mkdir()

    assert_refused(folder, capsys, "more")


def test_an_extra_file_is_refused_even_with_a_checksum(folder, capsys):
    (folder / "notes.txt").write_text("the answer")
    update_manifest(folder)

    assert_refused(folder, capsys, "notes.txt")


def test_a_renamed_file_is_refused(folder, capsys):
    (folder / "impact.json").rename(folder / "impact-1.json")

    assert_refused(folder, capsys, "impact.json", "impact-1.json")


def test_a_file_name_cannot_control_the_terminal(folder, capsys):
    (folder / "a\x1b[2J\nerror: b").write_text("")

    assert_refused(folder, capsys, "a\\x1b[2J\\nerror: b")


# --- What the manifest must cover


@pytest.mark.parametrize("field", ["checksums", "item_counts"])
def test_the_manifest_must_cover_the_evidence(folder, capsys, field):
    path = folder / "manifest.json"
    manifest = json.loads(path.read_text())
    del manifest[field]["evidence.jsonl"]
    path.write_text(json.dumps(manifest))

    assert_refused(folder, capsys, "manifest.json", field, "evidence.jsonl")


@pytest.mark.parametrize(
    ("field", "value"), [("checksums", "0" * 64), ("item_counts", 1)]
)
def test_the_manifest_cannot_cover_a_file_that_is_not_there(
    folder, capsys, field, value
):
    path = folder / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest[field]["ledger.jsonl"] = value
    path.write_text(json.dumps(manifest))

    assert_refused(folder, capsys, "manifest.json", field, "ledger.jsonl")


def test_a_wrong_item_count_is_refused(folder, capsys):
    path = folder / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest["item_counts"]["evidence.jsonl"] = 3
    path.write_text(json.dumps(manifest))

    assert_refused(folder, capsys, "evidence.jsonl", "2 items", "3")


# --- JSON that two programs could read differently


@pytest.mark.parametrize("name", ["manifest.json", "evidence.jsonl", "impact.json"])
def test_a_duplicate_key_is_refused(folder, capsys, name):
    path = folder / name
    first, rest = path.read_text().split("{", 1)
    # The second one spells the same key in another way.
    path.write_text(f'{first}{{"twice": 1, "\\u0074wice": 2, {rest}')
    if name != "manifest.json":
        update_manifest(folder)

    assert_refused(folder, capsys, name, "duplicate key", "twice")


def test_a_duplicate_key_deep_inside_a_payload_is_refused(folder, capsys):
    path = folder / "evidence.jsonl"
    text = path.read_text()
    assert '"value": 40' in text
    path.write_text(text.replace('"value": 40', '"value": [{"a": 1, "a": 1}]'))
    update_manifest(folder)

    assert_refused(folder, capsys, "evidence.jsonl line 2", "duplicate key", "a")


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e999", "-1e999"])
def test_a_number_that_is_not_finite_is_refused(folder, capsys, number):
    path = folder / "evidence.jsonl"
    path.write_text(path.read_text().replace('"value": 40', f'"value": {number}'))
    update_manifest(folder)

    assert_refused(folder, capsys, "evidence.jsonl line 2", number)


def test_the_words_nan_and_infinity_are_fine_as_text(tmp_path):
    payload = {"message": "NaN, Infinity", "value": 1.5e3}
    write_case(tmp_path, changed(VALID_CASE, ("evidence", 0, "payload"), payload))

    assert main(["replay", str(tmp_path)]) == 0


def test_json_that_is_nested_too_deeply_is_refused(folder, capsys):
    path = folder / "evidence.jsonl"
    deep = "[" * 200_000 + "]" * 200_000
    path.write_text(path.read_text().replace('"value": 40', f'"value": {deep}'))
    update_manifest(folder)

    assert_refused(folder, capsys, "evidence.jsonl line 2")
