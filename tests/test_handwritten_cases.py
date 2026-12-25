import hashlib
import json
from pathlib import Path

import pytest

from evals.label import Label
from rootcase.case import Case

ROOT = Path(__file__).parents[1]
CASES = ROOT / "cases"
LABELS = ROOT / "labels"
CASE_IDS = ["case-001", "case-002", "case-003"]


def read_evidence(folder):
    lines = (folder / "evidence.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


@pytest.fixture(params=CASE_IDS)
def folder(request):
    return CASES / request.param


def test_case_matches_the_schema(folder):
    data = {
        "manifest": json.loads((folder / "manifest.json").read_text(encoding="utf-8")),
        "evidence": read_evidence(folder),
        "impact": json.loads((folder / "impact.json").read_text(encoding="utf-8")),
    }

    case = Case.model_validate_json(json.dumps(data))

    assert case.manifest.case_id == folder.name


def test_checksums_and_counts_match_the_files(folder):
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    actual = {
        name: hashlib.sha256((folder / name).read_bytes()).hexdigest()
        for name in ("evidence.jsonl", "impact.json")
    }

    assert manifest["checksums"] == actual
    assert manifest["item_counts"] == {"evidence.jsonl": len(read_evidence(folder))}


def test_case_folder_has_no_extra_files(folder):
    # A stray note or label here could give away the answer.
    names = {path.name for path in folder.iterdir()}

    assert names == {"manifest.json", "evidence.jsonl", "impact.json"}


@pytest.mark.parametrize("case_id", CASE_IDS)
def test_label_fits_its_case(case_id):
    text = (LABELS / f"{case_id}.json").read_text(encoding="utf-8")
    label = Label.model_validate_json(text)
    evidence_ids = {item["id"] for item in read_evidence(CASES / case_id)}

    assert label.case_id == case_id
    assert set(label.reference_evidence) - evidence_ids == set()


@pytest.mark.parametrize("case_id", CASE_IDS)
def test_case_does_not_name_the_answer(case_id):
    label = json.loads((LABELS / f"{case_id}.json").read_text(encoding="utf-8"))

    for path in (CASES / case_id).iterdir():
        text = path.read_text(encoding="utf-8").lower()
        for name in (label["mechanism"] or "", label["expected_verdict"]):
            assert not name or name.lower() not in text
