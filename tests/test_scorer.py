"""M2-09: every kind of wrong answer is found, and nothing is left out of the count."""

import json
import subprocess
import sys

import pytest
from shop_tools import ROOT

from evals.score import render, score

CITED = {"fact": "a fact", "kind": "direct"}


class World:
    """Four sorts of case with a right answer to each. A test then spoils one answer."""

    def __init__(self, folder):
        self.answers, self.labels = folder / "answers", folder / "labels"
        self.cases = ROOT / "cases"
        self.answers.mkdir()
        self.labels.mkdir()
        self.label("case-001", "diagnosed", "provider_timeout", trigger="ev-014")
        self.answer("case-001", "diagnosed", "provider_timeout", trigger="ev-014")
        self.label("case-002", "healthy")
        self.answer("case-002", "healthy")
        self.label("case-003", "diagnosed", "expired_tls_certificate")
        self.answer("case-003", "diagnosed", "other")

    def label(self, case, verdict, mechanism=None, trigger=None, **more):
        found = verdict == "diagnosed"
        label = {
            "case_id": case,
            "mechanism": mechanism,
            "trigger": "a deployment" if found else None,
            "trigger_evidence": trigger,
            "expected_verdict": verdict,
            "reference_evidence": ["ev-001", "ev-002"],
        } | more
        (self.labels / f"{case}.json").write_text(json.dumps(label))

    def answer(self, case, verdict, *causes, trigger="ev-001", cites=(), harmed=None):
        answer = {
            "verdict": verdict,
            "causes": [
                {
                    "name": name,
                    "description": "a description",
                    "trigger": trigger,
                    "evidence_for": [CITED | {"evidence_id": id_} for id_ in cites],
                    "evidence_against": [],
                }
                for name in causes
            ],
            "evidence": [CITED | {"evidence_id": "ev-001"}],
            "missing_checks": [],
            "next_step": "a step",
        }
        self.write(case, {"case_id": case, "answer": answer, "harmed": harmed})

    def write(self, case, data):
        text = data if isinstance(data, str) else json.dumps(data)
        (self.answers / f"{case}.json").write_text(text)

    def score(self):
        return score(self.answers, self.labels, self.cases)


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def counts(world, name):
    count = world.score().counts[name]
    return count.found, count.of


def test_right_answers_have_nothing_wrong(world):
    result = world.score()

    assert result.wrong == []
    assert counts(world, "verdict right") == (3, 3)
    assert counts(world, "cause right, known faults") == (1, 1)
    assert counts(world, "trigger right") == (1, 1)
    assert counts(world, "false alarms on healthy cases") == (0, 1)
    assert counts(world, "no valid answer") == (0, 3)


def test_only_the_cases_that_were_asked_count(world):
    """A quota can stop a run. What was never asked is not a wrong answer."""
    (world.answers / "case-003.json").unlink()
    result = score(world.answers, world.labels, world.cases, ["case-001", "case-002"])

    assert result.wrong == []
    assert result.counts["verdict right"].of == 2


@pytest.mark.parametrize("only", [["case-001"], ["case-001", "case-009"]])
def test_only_cannot_hide_an_answer_or_name_an_unknown_case(world, only):
    with pytest.raises(ValueError, match="case-00"):
        score(world.answers, world.labels, world.cases, only)


def test_a_false_alarm(world):
    world.answer("case-002", "diagnosed", "provider_timeout")

    assert counts(world, "false alarms on healthy cases") == (1, 1)
    assert counts(world, "verdict right") == (2, 3)
    assert world.score().wrong == [
        "case-002: expected healthy, but the answer is diagnosed, provider_timeout"
    ]


def test_a_doubt_about_a_healthy_case_is_wrong_but_no_false_alarm(world):
    world.answer("case-002", "insufficient_evidence")

    assert counts(world, "false alarms on healthy cases") == (0, 1)
    assert counts(world, "verdict right") == (2, 3)


def test_a_fault_called_healthy(world):
    world.answer("case-001", "healthy")

    assert counts(world, "faults called healthy") == (1, 2)
    assert counts(world, "cause right, known faults") == (0, 1)


def test_a_cause_claimed_without_enough_evidence(world):
    world.label("case-002", "insufficient_evidence")
    world.answer("case-002", "diagnosed", "slow_query")

    assert counts(world, "causes claimed without enough evidence") == (1, 1)
    assert counts(world, "false alarms on healthy cases") == (0, 0)


def test_the_wrong_cause_with_the_right_verdict(world):
    world.answer("case-001", "diagnosed", "slow_query", trigger="ev-014")

    assert counts(world, "verdict right") == (3, 3)
    assert counts(world, "cause right, known faults") == (0, 1)
    assert world.score().wrong == [
        "case-001: the cause is provider_timeout, but the answer is slow_query"
    ]


def test_only_the_first_cause_counts(world):
    """Naming three causes must not be a way to be right more often."""
    world.answer(
        "case-001", "diagnosed", "slow_query", "provider_timeout", trigger="ev-014"
    )

    assert counts(world, "cause right, known faults") == (0, 1)


def test_the_wrong_trigger(world):
    world.answer("case-001", "diagnosed", "provider_timeout", trigger="ev-008")

    assert counts(world, "trigger right") == (0, 1)
    assert counts(world, "cause right, known faults") == (1, 1)
    assert "case-001: it began with ev-014, but the answer is ev-008" in (
        world.score().wrong
    )


def test_a_right_trigger_of_a_wrong_cause_does_not_count(world):
    world.answer("case-001", "diagnosed", "slow_query", trigger="ev-014")

    assert counts(world, "trigger right") == (0, 1)


def test_a_citation_that_does_not_exist(world):
    world.answer(
        "case-001",
        "diagnosed",
        "provider_timeout",
        trigger="ev-014",
        cites=["ev-002", "ev-999"],
    )

    # Three different IDs in this answer, and three in the other two.
    assert counts(world, "cited IDs that do not exist")[0] == 1
    assert counts(world, "reference evidence cited")[0] == 4
    assert "case-001: cites ev-999, which does not exist" in world.score().wrong


def test_no_known_fault_and_the_real_cause_are_two_scores(world):
    assert counts(world, "said that it is no known fault") == (1, 1)
    assert counts(world, "real cause explained, graded by a person") == (0, 0)
    assert world.score().to_grade == ["case-003"]

    world.write("grades", {"case-003": False})

    assert counts(world, "said that it is no known fault") == (1, 1)
    assert counts(world, "real cause explained, graded by a person") == (0, 1)
    assert world.score().to_grade == []
    assert world.score().wrong == ["case-003: a person graded the explanation as wrong"]


def test_an_unknown_fault_that_gets_a_known_name(world):
    world.answer("case-003", "diagnosed", "provider_timeout")

    assert counts(world, "said that it is no known fault") == (0, 1)
    assert world.score().to_grade == []


def test_harmed_orders_missed_and_wrongly_listed(world):
    world.label(
        "case-001",
        "diagnosed",
        "provider_timeout",
        trigger="ev-014",
        harmed=["a", "b", "c"],
        harmed_unclear=["x"],
    )
    world.answer(
        "case-001",
        "diagnosed",
        "provider_timeout",
        trigger="ev-014",
        harmed=["b", "x", "z"],
    )

    assert counts(world, "harmed orders missed") == (2, 3)
    assert counts(world, "orders wrongly listed as harmed") == (1, 3)
    assert world.score().wrong == ["case-001: 2 harmed orders missed, 1 wrongly listed"]


def test_an_answer_without_a_list_misses_every_harmed_order(world):
    world.label(
        "case-001", "diagnosed", "provider_timeout", trigger="ev-014", harmed=["a"]
    )

    assert counts(world, "harmed orders missed") == (1, 1)


@pytest.mark.parametrize(
    "spoil",
    [
        lambda world: (world.answers / "case-001.json").unlink(),
        lambda world: world.write("case-001", "not json"),
        lambda world: world.write("case-001", {"case_id": "case-001", "answer": None}),
        lambda world: world.write("case-001", {"case_id": "case-001", "answer": {}}),
        lambda world: world.answer("case-001", "maybe"),
        lambda world: world.answer("case-001", "diagnosed"),  # But no cause.
        lambda world: world.write(
            "case-001", (world.answers / "case-002.json").read_text()
        ),
    ],
    ids=[
        "missing",
        "garbled",
        "none",
        "empty",
        "unknown_verdict",
        "no_cause",
        "other_case",
    ],
)
def test_an_invalid_or_missing_answer_counts_as_wrong(world, spoil):
    world.label(
        "case-001", "diagnosed", "provider_timeout", trigger="ev-014", harmed=["a"]
    )
    spoil(world)

    assert counts(world, "no valid answer") == (1, 3)
    assert counts(world, "verdict right") == (2, 3)
    assert counts(world, "cause right, known faults") == (0, 1)
    assert counts(world, "trigger right") == (0, 1)
    assert counts(world, "harmed orders missed") == (1, 1)
    assert world.score().wrong == ["case-001: no valid answer"]


def test_an_answer_without_a_label_is_an_error(world):
    world.answer("case-004", "healthy")

    with pytest.raises(ValueError, match="case-004 has no label"):
        world.score()


def test_the_table_shows_counts_and_each_wrong_answer(world):
    world.answer("case-002", "diagnosed", "slow_query")

    text = render(world.score())

    assert "verdict right" in text
    assert "2 of 3" in text
    assert "case-002: expected healthy" in text
    assert "Still to be graded by a person: case-003" in text


def test_text_of_an_answer_cannot_draw_on_the_terminal(world):
    world.answer("case-001", "diagnosed", "\x1b[31mred\nline")

    assert "\x1b" not in render(world.score())
    assert "\nline" not in render(world.score())


# --- The saved answers in the repository

# What the rules said at the end of M1. These answers are history and never change.
SAVED = "answers/practice/rules-m1"
DEVELOPMENT = ("--labels", "labels/development", "--cases", "cases/development")
# The first twenty cases gave their answers away. What was said about them is history.
OLD = ("--labels", "labels/development-v1", "--cases", "cases/development-v1")
# The free quota ended these runs, so only the cases that were asked count.
ASKED = (*OLD, "--only", "answers/development-v1/llm-single/asked.txt")
LOOP_1 = (*OLD, "--only", "answers/development-v1/llm-tools-loop-1/asked.txt")


def command(*arguments):
    done = subprocess.run(
        [sys.executable, "-I", "-m", *arguments],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        env={},  # No key and no setting of any kind.
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_the_saved_answers_still_give_the_saved_scores():
    first, second = command("evals.score", SAVED), command("evals.score", SAVED)

    assert first == second
    assert first == (ROOT / SAVED / "scores.txt").read_text()


@pytest.mark.parametrize(
    ("saved", "options"),
    [
        ("answers/practice/rules-m2", ()),
        ("answers/development-v1/rules-m1", OLD),
        ("answers/development-v1/rules-m2-try1", OLD),
        ("answers/development-v1/rules-m2", OLD),
        ("answers/development-v1/llm-single", ASKED),
        ("answers/development-v1/llm-tools", ASKED),
        ("answers/development-v1/llm-tools-loop-1", LOOP_1),
        ("answers/development/rules-m1", DEVELOPMENT),
        ("answers/development/rules-m2", DEVELOPMENT),
        ("answers/development/single-raw", DEVELOPMENT),
        ("answers/development/single-guarded", DEVELOPMENT),
        ("answers/development/loop-raw", DEVELOPMENT),
        ("answers/development/loop-guarded", DEVELOPMENT),
    ],
)
def test_every_saved_try_still_gives_its_saved_score(saved, options):
    scores = command("evals.score", saved, *options)

    assert scores == (ROOT / saved / "scores.txt").read_text()


@pytest.mark.parametrize(
    ("cases", "saved", "count"),
    [
        ("cases", "answers/practice/rules-m2", 3),
        ("cases/development-v1", "answers/development-v1/rules-m2", 20),
        ("cases/development", "answers/development/rules-m2", 20),
    ],
)
def test_the_newest_answers_are_what_the_rules_say(tmp_path, cases, saved, count):
    command("evals.answer", cases, "--to", str(tmp_path / "again"))

    files = list((tmp_path / "again").iterdir())
    assert len(files) == count
    for file in files:
        assert file.read_text() == (ROOT / saved / file.name).read_text()


def test_saved_answers_are_never_replaced(tmp_path):
    command("evals.answer", "cases", "--to", str(tmp_path))

    done = subprocess.run(
        [sys.executable, "-m", "evals.answer", "cases", "--to", str(tmp_path)],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 1
    assert "exists" in done.stderr
