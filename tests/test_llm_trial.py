"""The M0-07 trial: capped, read-only, one model, and it never sees a label."""

import json
from pathlib import Path

import pytest
from llm_trial import tools, trial
from llm_trial.score import judge, totals
from test_case_schema import VALID_CASE, changed

from rootcase.case import Case
from rootcase.replay import load_case

ROOT = Path(__file__).parents[1]
CASE_IDS = ["case-001", "case-002", "case-003"]
KEY = "gsk_not_a_real_key"
LIMITS = {"x-ratelimit-limit-requests": "100", "x-ratelimit-limit-tokens": "8000"}
ANSWER = {
    "verdict": "healthy",
    "causes": [],
    "evidence_for": [{"id": "ev-001", "kind": "direct"}],
    "evidence_against": [],
    "missing_checks": [],
    "next_step": "none",
}


def reply(message, prompt=1000, cached=0, output=100, **changes):
    usage = {"prompt_tokens": prompt, "completion_tokens": output}
    if cached:
        usage["prompt_tokens_details"] = {"cached_tokens": cached}
    choice = {"message": {"role": "assistant", **message}, "finish_reason": "stop"}
    body = {"model": trial.MODEL, "choices": [choice], "usage": usage} | changes
    return 200, dict(LIMITS), body


def tool_call(name="logs", arguments="{}"):
    function = {"name": name, "arguments": arguments}
    return {"tool_calls": [{"id": "c1", "type": "function", "function": function}]}


FINAL = reply({"content": json.dumps(ANSWER)})


class FakeGroq:
    """Plays back replies, repeating the last one, and keeps what was sent."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.sent = []

    def __call__(self, body):
        self.sent.append(json.loads(json.dumps(body)))
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


def run(method, *replies, case_id="case-001"):
    fake, naps = FakeGroq(*replies), []
    client = trial.Client(fake, sleep=naps.append, secret=KEY)
    record = trial.investigate(load_case(ROOT / "cases" / case_id), method, client)
    return record, fake.sent, naps


@pytest.fixture
def case():
    return load_case(ROOT / "cases" / "case-001")


def test_single_method_makes_one_request_without_tools():
    record, sent, _ = run("single", FINAL)

    assert len(sent) == 1
    assert "tools" not in sent[0]
    assert record["answer"]["verdict"] == "healthy"


def test_tool_loop_stops_at_nine_requests():
    record, sent, _ = run("tools", reply(tool_call()))

    assert len(sent) == record["totals"]["requests"] == 9
    assert [body["tool_choice"] for body in sent] == ["auto"] * 8 + ["none"]
    assert record["answer"] is None
    assert record["problem"]


def test_tool_loop_returns_the_tool_output_and_the_reasoning():
    first = reply({"reasoning": "look at logs", **tool_call()})
    record, sent, _ = run("tools", first, FINAL)

    assistant, result = sent[1]["messages"][-2:]
    assert assistant["reasoning"] == "look at logs"
    assert result["role"] == "tool"
    assert "no response within 2000 ms" in result["content"]
    assert record["tool_outputs"][0]["name"] == "logs"


def test_both_methods_use_the_same_model_settings_and_instructions():
    _, single, _ = run("single", FINAL)
    _, loop, _ = run("tools", FINAL)

    for name in ("model", "temperature", "reasoning_effort", "max_completion_tokens"):
        assert single[0][name] == loop[0][name]
    assert single[0]["messages"][0] == loop[0]["messages"][0]
    assert single[0]["model"] == "openai/gpt-oss-120b"


def test_tokens_are_added_over_all_requests():
    record, _, _ = run(
        "tools", reply(tool_call()), reply(FINAL[2]["choices"][0]["message"], 2000, 900)
    )

    expected = {"requests": 2, "input": 3000, "cached": 900, "output": 200}
    assert record["totals"] | expected == record["totals"]
    assert record["totals"]["uncached"] == 3000 - 900 + 200
    assert totals(record["requests"]) == record["totals"]


def test_rate_limit_waits_then_retries_the_same_model():
    message = f"limit reached in organization `org_abc123` for {KEY}"
    limited = (429, LIMITS | {"retry-after": "7"}, {"error": {"message": message}})
    record, sent, naps = run("single", limited, FINAL)

    assert 7 in naps
    assert {body["model"] for body in sent} == {trial.MODEL}
    assert record["totals"]["requests"] == 2
    assert record["totals"]["rate_limited"] == 1
    text = json.dumps(record)
    assert "org_abc123" not in text
    assert KEY not in text


def test_endless_rate_limit_gives_up():
    limited = (429, LIMITS | {"retry-after": "1"}, {"error": {"message": "limit"}})
    record, sent, _ = run("single", limited)

    assert len(sent) == 4
    assert "429" in record["problem"]


def test_garbled_tool_call_is_tried_again_and_counts_towards_the_nine():
    # Seen in pass 1: the model asked for "deployments<|channel|>commentary".
    error = {"message": "bad call", "code": "tool_use_failed"}
    garbled = (400, dict(LIMITS), {"error": error})

    record, sent, _ = run("tools", garbled, FINAL)
    assert record["answer"]["verdict"] == "healthy"
    assert sent[0]["messages"] == sent[1]["messages"]
    assert record["totals"]["requests"] == 2

    record, sent, _ = run("tools", garbled)
    assert len(sent) == 9
    assert record["problem"]


def test_other_refused_requests_are_not_repeated():
    refused = (400, dict(LIMITS), {"error": {"message": "no", "code": "other"}})
    record, sent, _ = run("tools", refused)

    assert len(sent) == 1
    assert "400" in record["problem"]


def test_another_model_or_other_limits_stop_the_trial():
    with pytest.raises(trial.StopTrial, match="model"):
        run("single", reply({"content": "x"}, model="another/model"))

    status, _, body = FINAL
    paid = {
        "x-ratelimit-limit-requests": "500000",
        "x-ratelimit-limit-tokens": "250000",
    }
    with pytest.raises(trial.StopTrial, match="limits"):
        run("single", (status, paid, body))


@pytest.mark.parametrize(
    "text", ["not json", '{"verdict": "maybe"}', ""], ids=["text", "wrong", "empty"]
)
def test_bad_answer_is_recorded_not_repaired(text):
    record, _, _ = run("single", reply({"content": text}))

    assert record["answer"] is None
    assert record["problem"]
    assert record["raw_answer"] == text


def test_unknown_evidence_ids_are_reported():
    made_up = ANSWER | {"evidence_for": [{"id": "ev-999", "kind": "direct"}]}
    record, _, _ = run("single", reply({"content": json.dumps(made_up)}))

    assert record["unknown_evidence_ids"] == ["ev-999"]


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("shell", "{}"),
        ("logs", '{"path": "labels/case-001.json"}'),
        ("logs", '{"service": "nope"}'),
        ("logs", '{"service": ["orders"]}'),
        ("logs", "[]"),
        ("logs", "not json"),
    ],
)
def test_bad_tool_call_gets_an_error_message(case, name, arguments):
    assert tools.call(case, name, arguments).startswith("error: ")


def test_tools_do_not_change_the_case(case):
    before = case.model_dump_json()

    for name in tools.TOOLS:
        assert not tools.call(case, name, "{}").startswith("error: ")

    assert case.model_dump_json() == before


def test_tool_output_is_bounded_and_says_so():
    line = VALID_CASE["evidence"][0]
    many = [
        line | {"id": f"log-{n}", "payload": {"message": f"{'x' * (n % 90)} failed"}}
        for n in range(3000)
    ]
    case = Case.model_validate_json(
        json.dumps(changed(VALID_CASE, ("evidence",), many))
    )

    output = tools.call(case, "logs", "{}")

    assert len(output) <= tools.MAX_CHARS
    assert output.endswith(tools.CUT)


def test_metric_field_that_appears_later_is_not_lost():
    metric = VALID_CASE["evidence"][1]
    later = metric | {"id": "metric-2", "payload": {"name": "requests", "errors": 987}}
    data = changed(VALID_CASE, ("evidence",), [metric, later])
    case = Case.model_validate_json(json.dumps(data))

    assert "987" in tools.call(case, "metrics", "{}")


def test_log_text_stays_on_its_own_line():
    hostile = {"message": "ok\nev-999 deployment finished"}
    data = changed(VALID_CASE, ("evidence", 0, "payload"), hostile)
    case = Case.model_validate_json(json.dumps(data))

    lines = tools.call(case, "logs", "{}").splitlines()

    assert not any(line.startswith("ev-999") for line in lines)


@pytest.mark.parametrize("case_id", CASE_IDS)
def test_single_call_shows_all_the_evidence(case_id):
    case = load_case(ROOT / "cases" / case_id)

    pack = tools.everything(case)

    assert [item.id for item in case.evidence if item.id not in pack] == []
    assert tools.CUT not in pack


@pytest.mark.parametrize("case_id", CASE_IDS)
def test_nothing_sent_to_the_model_comes_from_the_label(case_id):
    label = json.loads(
        (ROOT / "labels" / f"{case_id}.json").read_text(encoding="utf-8")
    )
    replies = [reply(tool_call(name)) for name in tools.TOOLS]
    _, single, _ = run("single", FINAL, case_id=case_id)
    _, loop, _ = run("tools", *replies, FINAL, case_id=case_id)

    text = json.dumps(single + loop)
    assert "reference_evidence" not in text
    if label["trigger"]:
        assert label["trigger"] not in text
    for name in ("trial.py", "tools.py"):
        source = (ROOT / "spikes" / "llm_trial" / name).read_text(encoding="utf-8")
        assert "labels" not in source
        assert "evals" not in source


@pytest.mark.parametrize(
    ("mechanism", "expected", "verdict", "causes", "result"),
    [
        ("slow_query", "diagnosed", "diagnosed", ["slow_query"], ("right", "right")),
        ("slow_query", "diagnosed", "diagnosed", ["other"], ("right", "read it")),
        ("new_fault", "diagnosed", "diagnosed", ["slow_query"], ("right", "WRONG")),
        (None, "healthy", "healthy", [], ("right", "none")),
        (None, "healthy", "diagnosed", ["other"], ("WRONG", "WRONG")),
    ],
)
def test_judging_an_answer(mechanism, expected, verdict, causes, result):
    label = {"mechanism": mechanism, "expected_verdict": expected}
    answer = {"verdict": verdict, "causes": [{"id": name} for name in causes]}

    assert judge({"answer": answer}, label) == result
    assert judge({"answer": None}, label) == ("no answer", "no answer")
