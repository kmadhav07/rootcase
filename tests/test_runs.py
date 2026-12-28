"""M3-07: the setup is frozen, each case runs once, and nothing that happened is lost."""

import json
import subprocess
from pathlib import Path

import pytest
from test_guardrails import EMAIL, KEY, answer
from test_investigator import LOOK, Scripted, fine, groq, says, wants
from test_replay import ROOT

from evals import runs, tally
from evals.score import score
from rootcase.confirm import signs
from rootcase.groq import DAILY_LIMIT, NO_REPLY
from rootcase.guardrails import Limits, definitions
from rootcase.investigator import INSTRUCTIONS, Reply
from rootcase.replay import load_case
from rootcase.tools import TOOLS

DEVELOPMENT = ROOT / "cases" / "development"
DEMO = ROOT / "cases" / "demo"
HARM = "case-20261226-173833-85d2e4"  # answer() is a right one for this case.
OTHER = "case-20261226-173042-49c682"
QUIET = "case-20261226-171345-c950e8"
STOPPED = Reply(problem=DAILY_LIMIT, tokens_in=0, tokens_out=0, raw={"status": 429})
RIGHT = [LOOK, says(answer())]


def quiet_options():
    return {"sleep": lambda seconds: None, "clock": lambda: 0.0}


def go(folder, *replies, cases=(HARM,), methods=("loop",), group="development"):
    """Run some cases with a provider that plays a script. Returns why it ended."""
    provider = Scripted(*replies)
    queue = [(DEVELOPMENT / case, method) for case in cases for method in methods]
    end = runs.run_all(folder / group, queue, provider, **quiet_options())
    return end, provider


def files(folder):
    return sorted(str(path.relative_to(folder)) for path in folder.rglob("*.json"))


# --- Frozen before the first run


def test_everything_that_can_change_a_result_is_frozen():
    setup = runs.setup()

    assert setup["provider"]["model"]["name"] == "openai/gpt-oss-120b"
    assert setup["provider"]["model"]["dollars_in"] == 0
    assert setup["provider"]["settings"]["temperature"] == 0
    assert setup["prompts"]["instructions"] == INSTRUCTIONS
    assert setup["tools"] == definitions()
    assert setup["limits"] == Limits().model_dump()
    assert setup["limits"]["tokens"] == 60_000
    assert setup["limits"]["dollars"] == 0
    assert len(setup["cases"]["development"]) == 20
    assert len(setup["labels"]) == 20
    for file in ("rootcase/tools.py", "rootcase/confirm.py", "evals/score.py"):
        assert len(setup["code"][f"src/{file}"]) == 64
    assert setup["code"]["src/evals/runs.py"]


def test_the_frozen_file_is_written_once(tmp_path):
    runs.freeze(tmp_path)
    before = (tmp_path / "frozen.json").read_bytes()

    runs.check_frozen(tmp_path)
    with pytest.raises(FileExistsError):
        runs.freeze(tmp_path)

    assert (tmp_path / "frozen.json").read_bytes() == before


@pytest.mark.parametrize(
    ("part", "change"),
    [
        ("prompts", lambda setup: setup["prompts"].update(instructions="Be nice.")),
        ("limits", lambda setup: setup["limits"].update(tokens=70_000)),
        ("tools", lambda setup: setup["tools"].pop()),
        ("provider", lambda setup: setup["provider"]["settings"].update(temperature=1)),
        ("cases", lambda setup: setup["cases"]["development"].update({HARM: "0"})),
        ("labels", lambda setup: setup["labels"].update({HARM: "0"})),
        ("code", lambda setup: setup["code"].update({"src/rootcase/tools.py": "0"})),
    ],
)
def test_a_changed_setup_is_refused_and_named(tmp_path, part, change):
    runs.freeze(tmp_path)
    path = tmp_path / "frozen.json"
    setup = json.loads(path.read_text())
    change(setup)
    path.write_text(json.dumps(setup))

    with pytest.raises(ValueError, match=f"changed since it was frozen: {part}"):
        runs.check_frozen(tmp_path)


def test_one_changed_byte_changes_a_checksum(tmp_path):
    (tmp_path / "a").write_text("ev-00001")
    before = runs.checksum(tmp_path / "a")
    (tmp_path / "a").write_text("ev-00002")
    assert runs.checksum(tmp_path / "a") != before


def test_nothing_runs_before_the_frozen_file_is_committed(tmp_path):
    def git(*words):
        who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        subprocess.run(["git", *who, *words], cwd=tmp_path, check=True)

    git("init", "-q")
    runs.freeze(tmp_path)
    with pytest.raises(ValueError, match="not committed"):
        runs.check_committed(tmp_path / "frozen.json")
    git("add", "frozen.json")
    with pytest.raises(ValueError, match="not committed"):
        runs.check_committed(tmp_path / "frozen.json")
    git("commit", "-qm", "frozen")
    runs.check_committed(tmp_path / "frozen.json")
    (tmp_path / "frozen.json").write_text("{}")
    with pytest.raises(ValueError, match="not committed"):
        runs.check_committed(tmp_path / "frozen.json")


def test_there_is_no_run_without_the_key_or_the_freeze(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    assert runs.main(["run", str(tmp_path)]) == 1
    assert "frozen.json" in capsys.readouterr().err

    runs.freeze(tmp_path)
    assert runs.main(["run", str(tmp_path)]) == 1
    assert "not committed" in capsys.readouterr().err

    monkeypatch.setattr(runs, "check_committed", lambda path: None)
    assert runs.main(["run", str(tmp_path)]) == 1
    assert "GROQ_API_KEY" in capsys.readouterr().err
    assert files(tmp_path) == ["frozen.json"]


def test_the_queue_has_each_case_once_with_each_method_and_the_demo_last():
    queue = runs.queue("development")
    assert len(queue) == len(set(queue)) == 40
    assert {method for _, method in queue} == {"single", "loop"}
    assert [path for path, _ in queue[::2]] == [path for path, _ in queue[1::2]]
    assert {path.parent.resolve() for path, _ in queue} == {DEVELOPMENT}
    assert list(runs.GROUPS) == ["development", "demo"]


# --- Each case once, and every attempt is kept


@pytest.mark.parametrize(
    ("replies", "outcome"),
    [
        (RIGHT, "answered"),
        ([says("I cannot help with that.")], "refused"),
        ([Reply(problem="Groq answered 401", raw=None)], "failed"),
        ([RuntimeError("broken")], "failed"),
        ([Reply(problem="busy", raw={"status": 429}, again="same")], "failed"),
    ],
)
def test_a_finished_run_is_never_repeated_whatever_it_said(tmp_path, replies, outcome):
    end, first = go(tmp_path, *replies)
    before = (tmp_path / "development" / f"{HARM}-loop-1.json").read_bytes()
    again, second = go(tmp_path, *RIGHT)

    assert end == again == "every run is done"
    assert json.loads(before)["outcome"] == outcome
    assert first.sent
    assert second.sent == []
    assert files(tmp_path) == [f"development/{HARM}-loop-1.json"]
    assert (tmp_path / "development" / f"{HARM}-loop-1.json").read_bytes() == before


@pytest.mark.parametrize(
    ("status", "headers", "problem"),
    [
        (429, {"retry-after": "900"}, DAILY_LIMIT),
        (0, {}, NO_REPLY),
        (503, {}, "Groq answered 503"),
    ],
)
def test_without_an_answer_of_groq_the_rest_waits(tmp_path, status, headers, problem):
    """The attempt is kept, and only then may the case be asked again."""
    look = fine(calls=("metrics", "logs", "deployments"))
    provider, sent = groq(look, (status, headers, {}))
    queue = [(DEVELOPMENT / case, "loop") for case in (HARM, QUIET)]

    end = runs.run_all(tmp_path, queue, provider, **quiet_options())

    assert end == f"stopped: {problem}"
    assert files(tmp_path) == [f"{HARM}-loop-1.json"]  # The next is not even tried.
    # Nobody knows what a 503 took, so each one counts in full until the run is over.
    assert len(sent) == (6 if status == 503 else 2)
    assert runs.open_runs(tmp_path, queue) == queue
    first = (tmp_path / f"{HARM}-loop-1.json").read_bytes()

    end = runs.run_all(tmp_path, queue[:1], Scripted(*RIGHT), **quiet_options())

    assert end == "every run is done"
    assert files(tmp_path) == [f"{HARM}-loop-1.json", f"{HARM}-loop-2.json"]
    assert (tmp_path / f"{HARM}-loop-1.json").read_bytes() == first
    assert runs.final(tmp_path, HARM, "loop").outcome == "answered"


class Killed(Scripted):
    def ask(self, request, seconds):
        if self.sent:
            raise KeyboardInterrupt
        return super().ask(request, seconds)


def test_a_run_that_was_killed_is_kept_and_begun_again(tmp_path):
    queue = [(DEVELOPMENT / HARM, "loop")]
    with pytest.raises(KeyboardInterrupt):
        runs.run_all(tmp_path, queue, Killed(*RIGHT), **quiet_options())
    assert json.loads((tmp_path / f"{HARM}-loop-1.json").read_text())["steps"]

    end = runs.run_all(tmp_path, queue, Scripted(*RIGHT), **quiet_options())

    assert end == "every run is done"
    assert files(tmp_path) == [f"{HARM}-loop-1.json", f"{HARM}-loop-2.json"]


def test_a_run_is_not_begun_without_enough_requests_left_today(tmp_path):
    few = {"x-ratelimit-remaining-requests": "11"}
    status, headers, body = fine(answer())
    provider, sent = groq((status, headers | few, body))
    queue = [(DEVELOPMENT / case, "single") for case in (HARM, QUIET)]

    end = runs.run_all(tmp_path, queue, provider, **quiet_options())

    assert end == "stopped: only 11 requests are left today"
    assert len(sent) == 1
    assert files(tmp_path) == [f"{HARM}-single-1.json"]


def test_two_programs_cannot_run_at_the_same_time(tmp_path):
    class Second(Scripted):
        def ask(self, request, seconds):
            with pytest.raises(BlockingIOError):
                go(tmp_path, *RIGHT)
            return super().ask(request, seconds)

    queue = [(DEVELOPMENT / HARM, "single")]
    runs.run_all(
        tmp_path / "development", queue, Second(says(answer())), **quiet_options()
    )
    assert files(tmp_path) == [f"development/{HARM}-single-1.json"]


def test_a_damaged_record_is_an_error_and_not_a_reason_to_ask_again(tmp_path):
    (tmp_path / "development").mkdir()
    (tmp_path / "development" / f"{HARM}-loop-1.json").write_text("{")
    with pytest.raises(ValueError, match=f"{HARM}-loop-1.json"):
        go(tmp_path, *RIGHT)


def test_no_other_provider_is_ever_asked():
    """There is one, and what fails there fails."""
    source = Path(runs.__file__).read_text()
    assert source.count("Groq(") == 1
    assert not any(name in source.lower() for name in ("bedrock", "boto", "openai."))


# --- What the model said and what was let through are counted apart


BROKEN = Reply(problem="Groq answered 401", raw=None, tokens_in=0, tokens_out=0)
INVENTED = answer().replace("ev-03388", "ev-99999")


@pytest.fixture
def three(tmp_path):
    """The loop: one answer accepted, one refused, one that never came."""
    folder = tmp_path / "runs"
    for case, *replies in [
        (HARM, *RIGHT),
        (OTHER, LOOK, says(INVENTED)),
        (QUIET, BROKEN),
    ]:
        go(folder, *replies, cases=(case,))
    go(
        folder,
        says("The cause is a release."),
        cases=(HARM, OTHER, QUIET),
        methods=("single",),
    )
    return folder


def saved(folder, kind, case):
    return json.loads((folder / kind / f"{case}.json").read_text())


def test_the_raw_and_the_guarded_answer_are_saved_apart(three, tmp_path):
    out = tmp_path / "answers"
    tally.write_answers(three, out)

    assert saved(out, "loop-raw", HARM)["answer"] == json.loads(answer())
    assert saved(out, "loop-guarded", HARM)["answer"] == json.loads(answer())
    assert saved(out, "loop-raw", OTHER)["answer"] == json.loads(INVENTED)
    assert saved(out, "loop-raw", OTHER)["raw"] == INVENTED
    assert saved(out, "loop-guarded", OTHER)["answer"] is None
    assert "ev-99999" in saved(out, "loop-guarded", OTHER)["problem"]
    for kind in ("loop-raw", "loop-guarded"):
        assert saved(out, kind, QUIET)["answer"] is None
        assert saved(out, kind, QUIET)["outcome"] == "failed"
    # What is no JSON is not repaired, and stays as it was.
    assert saved(out, "single-raw", HARM)["answer"] is None
    assert saved(out, "single-raw", HARM)["raw"] == "The cause is a release."
    assert (out / "asked.txt").read_text().split() == sorted([HARM, OTHER, QUIET])


def test_a_fallback_is_never_an_answer_of_the_model(three, tmp_path):
    """The rules are right about all three. That is no merit of the model."""
    for name in (OTHER, QUIET):
        [record] = runs.attempts(three / "development", name, "loop")
        assert record.fallback
    out = tmp_path / "answers"
    tally.write_answers(three, out)

    def counts(kind):
        labels, asked = ROOT / "labels" / "development", (out / "asked.txt")
        only = asked.read_text().split()
        result = score(out / kind, labels, DEVELOPMENT, only=only)
        return [
            result.counts[name].found
            for name in (
                "no valid answer",
                "verdict right",
                "cited IDs that do not exist",
            )
        ]

    assert counts("loop-raw") == [1, 2, 3]  # All three IDs belong to another case.
    assert counts("loop-guarded") == [2, 1, 0]
    assert counts("single-raw") == counts("single-guarded") == [3, 0, 0]


def test_only_cases_that_both_methods_finished_are_compared(tmp_path):
    folder, out = tmp_path / "runs", tmp_path / "answers"
    go(folder, says(answer()), cases=(HARM, QUIET), methods=("single",))
    go(folder, *RIGHT)
    go(folder, LOOK, STOPPED, cases=(QUIET,))
    tally.write_answers(folder, out)

    assert files(out) == [f"{kind}/{HARM}.json" for kind in KINDS]
    text = tally.summary(folder)
    assert "The 1 cases of both" in text
    assert f"{QUIET} loop 1: interrupted, kept: {DAILY_LIMIT}" in text
    assert f"{QUIET} loop: not run yet" in text
    assert text.count("not run yet") == 37


KINDS = ("loop-guarded", "loop-raw", "single-guarded", "single-raw")


def test_more_runs_add_answers_and_change_none(tmp_path):
    folder, out = tmp_path / "runs", tmp_path / "answers"
    go(folder, says(answer()), methods=runs.METHODS)
    tally.write_answers(folder, out)
    first = (out / "loop-raw" / f"{HARM}.json").read_bytes()
    go(folder, says("no"), cases=(QUIET,), methods=runs.METHODS)
    tally.write_answers(folder, out)

    assert len(files(out)) == 8
    path = out / "loop-raw" / f"{HARM}.json"
    assert path.read_bytes() == first
    path.write_text("{}")
    with pytest.raises(ValueError, match="is not what the record says"):
        tally.write_answers(folder, out)
    assert path.read_text() == "{}"


# --- The summary


def row(text, name):
    [line] = [line for line in text.splitlines() if line.startswith(f"{name}  ")]
    return line.removeprefix(name).split()


def test_two_numbers_never_touch():
    cells = ["3,512 / 4,092", "8,638 / 22,380"]
    [_, line, _] = tally.table("t", ["a", "b"], {"n": cells})

    assert line.split() == ["n", *" ".join(cells).split()]


SAVED_RUNS = ROOT / "docs/m3/runs"


def test_the_saved_runs_are_complete_and_give_the_saved_summary():
    for group in runs.GROUPS:
        assert not runs.open_runs(SAVED_RUNS / group, runs.queue(group))
    assert tally.summary(SAVED_RUNS) == (SAVED_RUNS / "summary.txt").read_text()


def test_the_saved_answers_are_what_the_saved_runs_say(tmp_path):
    tally.write_answers(SAVED_RUNS, tmp_path)

    made = [path for path in tmp_path.rglob("*") if path.is_file()]
    assert len(made) == 4 * 20 + 1
    for path in made:
        saved = ROOT / "answers/development" / path.relative_to(tmp_path)
        assert path.read_text() == saved.read_text()


def test_wrong_runs_and_wrong_claims_are_counted_apart():
    wrong_runs, claims, extra = {}, {}, []
    for method, records in tally.finished(SAVED_RUNS).items():
        wrong_runs[method], claims[method] = 0, [0, 0]
        for case_id, record in records.items():
            label = json.loads(
                (ROOT / "labels/development" / f"{case_id}.json").read_text()
            )
            said = tally.raw(record)
            known = (label["mechanism"], label["trigger_evidence"])
            right = [(c["name"], c["trigger"]) == known for c in said["causes"]]
            fine = said["verdict"] == label["expected_verdict"] and all(right[:1])
            wrong_runs[method] += not fine
            claims[method][0] += right.count(True)
            claims[method][1] += right.count(False)
            if fine and not all(right):
                extra.append((case_id, method))

    assert wrong_runs == {"single": 7, "loop": 6}
    assert claims == {"single": [8, 7], "loop": [9, 7]}
    assert extra == [("case-20261226-173354-46507d", "loop")]  # 14 is 13 and this one.


def test_unknown_tokens_are_not_added_to_the_measured_ones():
    highest = {}
    unknown = 0
    for records in tally.finished(SAVED_RUNS).values():
        for case_id, record in records.items():
            used = tally.usage(record)
            most = used["at most"] - used["input"] - used["output"]
            unknown += most
            measured, at_most = highest.get(case_id, (0, 0))
            measured += used["uncached"]
            highest[case_id] = (measured, at_most + used["uncached"] + most)

    assert unknown == 50_054
    assert max(measured for measured, _ in highest.values()) == 26_120
    assert max(at_most for _, at_most in highest.values()) == 35_387


def test_each_way_to_end_is_counted_on_its_own(three):
    text = tally.summary(three)

    assert row(text, "finished runs") == ["3", "3"]
    assert row(text, "answered") == ["0", "1"]
    assert row(text, "refused by the guardrails") == ["3", "1"]
    assert row(text, "failed, no answer") == ["0", "1"]
    assert row(text, "shown the rules' answer instead") == ["3", "2"]


def test_what_was_said_is_counted_for_all_methods_apart(three):
    """The columns: rules, single raw, single guarded, loop raw, loop guarded."""
    text = tally.summary(three)

    assert "The 3 cases of both" in text
    assert row(text, "verdict diagnosed") == ["2", "0", "0", "2", "1"]
    assert row(text, "verdict healthy") == ["1", "0", "0", "0", "0"]
    assert row(text, "verdict insufficient_evidence") == ["0"] * 5
    assert row(text, "no verdict") == ["0", "3", "3", "1", "2"]
    assert row(text, "causes named") == ["2", "0", "0", "2", "1"]
    assert row(text, "causes supported") == ["2", "0", "0", "1", "1"]
    # The refused answer blames a change of another case.
    assert row(text, "causes not confirmed") == ["0", "0", "0", "1", "0"]
    assert row(text, "causes not checked") == ["0"] * 5


@pytest.mark.parametrize(
    "said",
    [
        "[]",
        "[1]",
        "null",
        '{"causes": 1}',
        '{"causes": [1, {}]}',
        '{"verdict": ["x"]}',
        "[" * 9999,
    ],
)
def test_a_raw_answer_can_have_any_form(tmp_path, said):
    go(tmp_path / "runs", says(said), methods=runs.METHODS)
    tally.write_answers(tmp_path / "runs", tmp_path / "answers")
    text = tally.summary(tmp_path / "runs")

    assert row(text, "no verdict")[1:] == ["1"] * 4
    unreadable = "2" if "{}" in said else "0"
    assert row(text, "causes unreadable") == ["0", unreadable, "0", unreadable, "0"]


def test_partial_citations_are_counted_apart_from_support(tmp_path):
    """Pool starvation needs two facts. This answer brings one of them."""
    name = "case-20261226-171644-ca7a64"
    case = load_case(DEVELOPMENT / name)
    [cause] = tally.by_the_rules(case)["causes"]
    [_, empty] = signs(case, "pool_starvation")
    cause |= {
        "description": "Requests wait for a connection.",
        "evidence_for": [{"evidence_id": empty[0].id, "kind": "direct"}],
        "evidence_against": [],
    }
    said = says(answer(causes=[cause]))
    go(tmp_path, said, cases=(name,), methods=runs.METHODS)
    text = tally.summary(tmp_path)

    assert row(text, "causes supported")[1] == "1"
    assert row(text, "supported with partial citations")[:2] == ["0", "1"]


def test_tokens_are_counted_as_groq_does(tmp_path):
    status, headers, body = fine(answer())
    body["usage"] |= {"prompt_tokens_details": {"cached_tokens": 60}}
    lost = {"error": {"code": "output_parse_failed", "failed_generation": "x"}}
    provider, _ = groq(
        (429, {"retry-after": "3"}, {}),
        (429, {"retry-after": "3"}, {}),
        (400, headers, lost),
        (status, headers, body),
    )
    queue = [(DEVELOPMENT / HARM, "single")]
    runs.run_all(tmp_path / "development", queue, provider, **quiet_options())
    record = runs.final(tmp_path / "development", HARM, "single")
    used = tally.usage(record)

    assert used.pop("at most") > 3000  # Nobody knows what the lost reply took.
    assert used == {
        "requests": 4,
        "busy": 2,
        "unknown": 1,
        "input": 100,
        "cached": 60,
        "output": 10,
        "uncached": 50,
    }
    go(tmp_path, says(answer()))
    text = tally.summary(tmp_path)
    assert "  uncached tokens: 160\n" in text  # 50 and 110.
    assert "  if nothing is cached: 220\n" in text


def test_waiting_is_not_time_of_the_model(tmp_path):
    ticks = iter(range(1000))
    reply = says(answer()).model_copy(update={"raw": {"waited_s": 0.25}})
    provider = Scripted(reply)
    queue = [(DEVELOPMENT / HARM, "single")]
    options = {"sleep": lambda seconds: None, "clock": lambda: float(next(ticks))}
    runs.run_all(tmp_path, queue, provider, **options)

    work, whole = tally.seconds(runs.final(tmp_path, HARM, "single"))
    assert work == 0.75
    assert whole > 1


# --- The demo is in no score


def test_the_demo_is_a_sealed_case_with_a_neutral_name():
    [folder] = DEMO.glob("case-*")
    case = load_case(folder)

    charged_twice = [
        order for order in case.impact.harmed if order.state == "needs_reconciliation"
    ]
    assert len(charged_twice) > 10
    text = "".join(path.read_text() for path in folder.iterdir()).lower()
    for word in ("double", "demo", "fresh_payment", "twice", "bug", "patch"):
        assert word not in text, word


def test_the_demo_is_in_no_score_total_or_label():
    [folder] = DEMO.glob("case-*")
    for place in ("answers", "labels", "cases/development", "cases/development-v1"):
        for path in (ROOT / place).rglob("*"):
            assert folder.name not in path.name
            if path.is_file():
                assert folder.name not in path.read_text(errors="replace"), path
    assert tally.GROUP == "development"


@pytest.mark.parametrize("method", runs.METHODS)
def test_no_model_sees_what_came_after_the_cutoff_of_the_demo(tmp_path, method):
    [folder] = DEMO.glob("case-*")
    case = load_case(folder)
    every_tool = wants(*TOOLS)
    provider = Scripted(*([every_tool] if method == "loop" else []), says(answer()))
    runs.run_all(tmp_path, [(folder, method)], provider, **quiet_options())
    sent = json.dumps(provider.sent)

    assert "ev-02146" in sent  # The release of Orders.
    assert "arrived too late" in str(case.manifest.known_gaps)
    for later in ("arrived too late", "never sent", "needs_reconciliation"):
        assert later not in sent
    assert not [order for order in case.impact.harmed if order.order_id in sent]


def test_a_run_of_the_demo_changes_no_number(three, tmp_path):
    before = tally.summary(three)
    tally.write_answers(three, tmp_path / "one")

    [demo] = DEMO.glob("case-*")
    queue = [(demo, method) for method in runs.METHODS]
    provider = Scripted(says(answer()))
    runs.run_all(three / "demo", queue, provider, **quiet_options())
    tally.write_answers(three, tmp_path / "two")

    assert len(files(three / "demo")) == 2
    assert tally.summary(three) == before
    assert files(tmp_path / "one") == files(tmp_path / "two")


# --- The records are public


def test_no_secret_is_in_a_record_or_an_answer(tmp_path):
    folder, out = tmp_path / "runs", tmp_path / "answers"
    for method in runs.METHODS:
        provider, _ = groq(fine(f"{KEY} {EMAIL} org_abc123"))
        queue = [(DEVELOPMENT / HARM, method)]
        runs.run_all(folder / "development", queue, provider, **quiet_options())
    tally.write_answers(folder, out)

    everything = [*folder.rglob("*.json"), *out.rglob("*.json")]
    assert len(everything) == 6
    for path in everything:
        for secret in (KEY, EMAIL, "org_abc123"):
            assert secret not in path.read_text()
