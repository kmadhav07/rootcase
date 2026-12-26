"""M2-12: both LLM methods on real cases, inside the free quota. Nothing is sent here."""

import json
import re

import pytest
from llm_quota import run, summary
from llm_trial import tools, trial
from test_llm_trial import KEY, ROOT, FakeGroq, reply, tool_call

from evals.score import Answer as Scored
from rootcase.replay import load_case

BIG = "case-20261226-131831-181688"  # 109,850 characters of harmed orders.
CASES = sorted((ROOT / "cases" / "development-v1").glob("case-*"))
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-")
ANSWER = {
    "verdict": "diagnosed",
    "causes": [
        {
            "name": "provider_timeout",
            "description": "late answers",
            "trigger": "ev-03672",
            "evidence_for": [{"evidence_id": "ev-21330", "kind": "direct"}],
            "evidence_against": [],
        }
    ],
    "evidence": [{"evidence_id": "ev-99999", "kind": "circumstantial"}],
    "missing_checks": [],
    "next_step": "look",
}
FINAL = reply({"content": json.dumps(ANSWER)})
REFUSED = (429, {"retry-after": "3000"}, {"error": {"message": "tokens per day"}})


def load(name=BIG):
    return load_case(ROOT / "cases" / "development-v1" / name)


def ask(method, *replies):
    fake = FakeGroq(*replies)
    client = trial.Client(fake, sleep=lambda seconds: None, secret=KEY)
    return run.investigate(load(), method, client), fake.sent


def test_impact_has_the_counts_but_no_order_ids():
    text = run.call(load(), "impact", "{}")

    counts = load().impact.model_dump(mode="json")["counts"]
    assert json.dumps(counts, separators=(",", ":")) in text
    assert "rule" in text
    assert not UUID.search(text)
    assert len(text) < 1000


def test_logs_leave_out_only_the_trace_id():
    old, new = tools.call(load(), "logs", "{}"), run.call(load(), "logs", "{}")

    assert "trace_id" in old
    assert "trace_id" not in new
    assert set(re.findall(r"ev-\d+", old)) <= set(re.findall(r"ev-\d+", new))


@pytest.mark.parametrize("folder", CASES, ids=lambda folder: folder.name[-6:])
def test_no_output_is_cut_and_nothing_tells_the_answer(folder):
    case = load_case(folder)
    text = run.first_message(case, "single")

    assert "[cut" not in text
    assert all(f"## {name}" in text for name in tools.TOOLS)
    for word in ("provider_timeout", "pool_starvation", "slow_query", "label"):
        assert word not in text
    assert "validation_regression" not in text


def test_both_methods_get_the_same_instructions_and_settings():
    _, [single] = ask("single", FINAL)
    _, [loop] = ask("tools", FINAL)

    assert single["messages"][0] == loop["messages"][0]
    assert "tools" not in single
    assert [t["function"]["name"] for t in loop["tools"]] == list(tools.TOOLS)
    assert {k: single[k] for k in trial.SETTINGS} == trial.SETTINGS
    assert {k: loop[k] for k in trial.SETTINGS} == trial.SETTINGS


def test_the_loop_ends_after_nine_requests():
    record, sent = ask("tools", reply(tool_call("impact")))

    assert len(sent) == trial.MAX_REQUESTS
    assert sent[-1]["tool_choice"] == "none"
    assert record["answer"] is None
    assert record["problem"] == "no answer within the request limit"


def test_tool_output_goes_back_to_the_model_as_data():
    record, sent = ask("tools", reply(tool_call("deployments")), FINAL)

    assert sent[1]["messages"][-1]["role"] == "tool"
    assert "ord-r18" in sent[1]["messages"][-1]["content"]
    assert [output["name"] for output in record["tool_outputs"]] == ["deployments"]


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "{}",
        json.dumps(ANSWER | {"verdict": "maybe"}),
        json.dumps(ANSWER | {"causes": []}),
        json.dumps(ANSWER | {"verdict": "healthy"}),
        json.dumps(ANSWER | {"extra": 1}),
    ],
)
def test_a_bad_answer_is_kept_and_never_repaired(text):
    record, sent = ask("single", reply({"content": text}))

    assert len(sent) == 1
    assert record["answer"] is None
    assert record["raw_answer"] == text
    assert record["problem"].startswith("answer does not fit")


def test_invented_ids_are_reported_and_the_scorer_can_read_the_answer():
    record, _ = ask("single", FINAL)

    assert record["unknown_evidence_ids"] == ["ev-99999"]
    scored = Scored.model_validate(run.for_the_scorer(load(), record))
    assert scored.answer.cause.trigger == "ev-03672"
    assert len(scored.harmed) == len(load().impact.harmed)


def test_an_unanswered_case_has_no_answer_to_score():
    record, _ = ask("single", reply({"content": "sorry"}))

    assert run.for_the_scorer(load(), record) is None


# --- Two faults of the M0 loop


def garbled(name, arguments):
    generation = json.dumps({"name": name, "arguments": arguments})
    error = {"code": "tool_use_failed", "failed_generation": generation}
    return 400, {}, {"error": error}


def test_a_garbled_tool_name_is_understood_and_not_asked_again():
    """It happened: 4 of 9 requests went to the same refused call."""
    bad = garbled("metrics<|channel|>commentary", {"service": "payments"})
    record, sent = ask("tools", bad, FINAL)

    assert len(sent) == 2
    assert record["problem"] is None
    [output] = record["tool_outputs"]
    assert (output["name"], output["garbled"]) == ("metrics", True)
    assert "charge_requests" in output["output"]
    assert "checkout_requests" not in output["output"]
    [asked, answered] = sent[1]["messages"][-2:]
    assert asked["tool_calls"][0]["function"]["name"] == "metrics"
    assert asked["tool_calls"][0]["id"] == answered["tool_call_id"]


@pytest.mark.parametrize(
    "bad",
    [
        garbled("shell<|channel|>commentary", {}),
        garbled("metricsandmore", {}),
        (400, {}, {"error": {"code": "tool_use_failed"}}),
        (
            400,
            {},
            {"error": {"code": "tool_use_failed", "failed_generation": "[1"}},
        ),
    ],
)
def test_what_is_not_clearly_one_of_the_tools_is_only_asked_again(bad):
    record, sent = ask("tools", bad, FINAL)

    assert record["tool_outputs"] == []
    assert sent[0]["messages"] == sent[1]["messages"]


SAVED = ROOT / "docs" / "m2" / "quota"


@pytest.mark.parametrize(
    ("file", "number", "tool"),
    [  # The names that Groq really refused: R1 in docs/m2/regressions-for-m3.md.
        ("loop-1/case-20261226-131831-181688-tools.json", 6, "metrics"),
        ("loop-1/case-20261226-131831-181688-tools.json", 9, "metrics"),
        ("loop-1/case-20261226-131601-5d405f-tools.json", 8, "impact"),
        ("runs/case-20261226-132107-4b9db0-tools.json", 7, "metrics"),
        # R4: thoughts are never taken for a tool call.
        ("runs/case-20261226-131329-786ab8-tools.json", 8, None),
    ],
)
def test_real_malformed_calls_that_were_saved(file, number, tool):
    request = json.loads((SAVED / file).read_text())["requests"][number - 1]

    assert request["status"] == 400
    message = run.understand(request, number)
    found = message and message["tool_calls"][0]["function"]["name"]
    assert found == tool


def test_the_model_is_told_how_many_calls_are_left():
    _, sent = ask("tools", reply(tool_call("impact")))

    assert sent[1]["messages"][-1]["content"].endswith("[7 tool calls left]")
    last = sent[-1]["messages"][-1]
    assert last["role"] == "user"
    assert "No tool calls are left" in last["content"]


def test_a_tool_that_is_asked_for_after_the_end_is_not_run():
    replies = [reply(tool_call("impact"))] * 8 + [garbled("logs", {})]
    record, sent = ask("tools", *replies)

    assert len(sent) == trial.MAX_REQUESTS
    assert len(record["tool_outputs"]) == 8
    assert record["problem"] == "no answer within the request limit"


# --- A whole run


def whole(tmp_path, *replies, left="100"):
    order = tmp_path / "order.txt"
    order.write_text("\n".join(folder.name for folder in CASES[:3]) + "\n")
    replies = [
        (status, headers | {"x-ratelimit-remaining-requests": left}, body)
        for status, headers, body in replies
    ]
    fake = FakeGroq(*replies)
    said = run.run(order, tmp_path / "runs", fake, sleep=lambda seconds: None)
    return said, sorted(file.name for file in (tmp_path / "runs").iterdir()), fake.sent


def test_a_run_goes_through_every_case_and_never_asks_twice(tmp_path):
    said, files, sent = whole(tmp_path, FINAL)
    assert (said, len(files), len(sent)) == ("every case is done", 6, 6)

    said, files, sent = whole(tmp_path, FINAL)
    assert (said, len(files), sent) == ("every case is done", 6, [])


def test_the_daily_limit_ends_the_run_and_the_failure_is_kept(tmp_path):
    said, files, sent = whole(tmp_path, FINAL, REFUSED)
    assert "daily limit" in said
    first = CASES[0].name
    assert files == [f"{first}-single.json", f"{first}-tools-stopped-1.json"]
    assert len(sent) == 2

    said, files, _ = whole(tmp_path, REFUSED)  # The next day began badly too.
    assert files[1:] == [f"{first}-tools-stopped-{n}.json" for n in (1, 2)]

    said, files, _ = whole(tmp_path, FINAL)
    assert (said, len(files)) == ("every case is done", 8)


def test_a_run_is_not_begun_without_enough_requests_left(tmp_path):
    said, files, sent = whole(tmp_path, FINAL, left="8")

    assert said == "only 8 requests are left today"
    assert (len(files), len(sent)) == (1, 1)


def test_the_key_is_in_no_file(tmp_path, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", KEY)
    whole(tmp_path, reply({"content": f"the key is {KEY}"}))

    for file in (tmp_path / "runs").iterdir():
        assert KEY not in file.read_text()


# --- Adding up


def test_the_summary_counts_finished_and_stopped_runs_apart(tmp_path):
    whole(tmp_path, FINAL, FINAL, FINAL, REFUSED)

    done, stopped = summary.read(tmp_path / "runs")

    assert [len(runs) for runs in done.values()] == [2, 1]
    assert [record["method"] for record in stopped] == ["tools"]
    facts = summary.describe([done[CASES[0].name]["tools"]], stopped)
    assert facts["tokens if nothing is cached, middle and most"] == (1100, 1100)
    assert facts["stopped by the daily limit"] == 1


def test_a_changed_total_is_noticed(tmp_path):
    whole(tmp_path, FINAL)
    file = next((tmp_path / "runs").iterdir())
    record = json.loads(file.read_text())
    record["totals"]["output"] = 1
    file.write_text(json.dumps(record))

    with pytest.raises(ValueError, match="do not match"):
        summary.read(tmp_path / "runs")


def test_the_middle():
    assert (summary.middle([3, 1, 2]), summary.middle([4, 1, 2, 3])) == (2, 2.5)
