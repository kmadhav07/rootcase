"""Groq's free plan. The only module that knows this provider and that uses a network.

Another provider needs a module like this one, and nothing else has to change.
"""

import json
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any

from pydantic import JsonValue, ValidationError

from rootcase.guardrails import Model
from rootcase.investigator import Reply, ToolCall
from rootcase.tools import TOOLS

URL = "https://api.groq.com/openai/v1/chat/completions"
MODEL = Model(name="openai/gpt-oss-120b", dollars_in=0, dollars_out=0)
SETTINGS: dict[str, JsonValue] = {
    "temperature": 0,
    "reasoning_effort": "medium",
    "max_completion_tokens": 3000,
}
# Every reply says which limits the account has. Others mean that it is not free.
FREE_LIMITS = {"x-ratelimit-limit-requests": "100", "x-ratelimit-limit-tokens": "8000"}
TOKENS_PER_SECOND = 8000 / 60
LONGEST_WAIT = 120  # Seconds. If Groq asks for more, the limit of the day is used up.
# Two problems in which no model answered. Whoever makes many runs must know them.
DAILY_LIMIT = "the free limit of the day is used up"
NO_REPLY = "no reply from Groq"
KEPT = ("role", "content", "reasoning", "tool_calls", "executed_tools")

# Takes a request and seconds. Gives a status (0: no connection), headers and a body.
type Connection = Callable[
    [dict[str, Any], float], tuple[int, Mapping[str, str], JsonValue]
]


def connect(key: str) -> Connection:
    def send(
        request: dict[str, Any], seconds: float
    ) -> tuple[int, Mapping[str, str], JsonValue]:
        ours = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": "python-client/1.0",
        }
        sent = urllib.request.Request(URL, json.dumps(request).encode(), ours)
        try:
            with urllib.request.urlopen(sent, timeout=min(seconds, 60)) as reply:
                status, headers, data = reply.status, reply.headers, reply.read()
        except urllib.error.HTTPError as error:
            status, headers, data = error.code, error.headers, error.read()
        except OSError as error:
            return 0, {}, str(error)
        text = data.decode(errors="replace")
        try:
            return status, dict(headers), json.loads(text)
        except ValueError:
            return status, dict(headers), text  # Kept as it came, for the record.

    return send


def understand(error: Mapping[str, Any]) -> dict[str, JsonValue] | None:
    """A tool call that Groq refused only because of its name, as a normal message.

    This model sometimes writes "metrics<|channel|>commentary" instead of "metrics".
    A name that is not exactly on our list is never guessed.
    """
    try:
        wanted = json.loads(error["failed_generation"])
        name = wanted["name"].partition("<|")[0]
        arguments = json.dumps(wanted["arguments"])
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    if name not in TOOLS:
        return None
    function = {"name": name, "arguments": arguments}
    call = {"id": "repaired", "type": "function", "function": function}
    return {"role": "assistant", "tool_calls": [call]}


def usable(message: Mapping[str, Any], **known: Any) -> Reply:
    """In the form that every provider gives. Raises if a part is missing."""
    message = {"role": "assistant"} | {k: message[k] for k in KEPT if message.get(k)}
    calls = [
        ToolCall(
            id=call["id"], **{k: call["function"][k] for k in ("name", "arguments")}
        )
        for call in message.get("tool_calls", [])
    ]
    return Reply(message=message, text=message.get("content"), calls=calls, **known)


class Groq:
    model = MODEL
    settings = SETTINGS

    def __init__(
        self,
        key: str,
        connection: Connection | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._key, self._send = key, connection or connect(key)
        self._sleep, self._clock = sleep, clock
        self._free, self._seen = 8000.0, clock()

    def _clean(self, data: object) -> Any:
        """Without the key and the account, because records are public."""
        text = json.dumps(data, ensure_ascii=False)
        # Half a character cannot be saved, so its number is written out.
        text = re.sub(r"[\ud800-\udfff]", lambda half: f"\\\\u{ord(half[0]):x}", text)
        text = text.replace(self._key, "[key]") if self._key else text
        text = re.sub(r"\borg_\w+", "[account]", text)
        return json.loads(text, parse_constant=str)

    def ask(self, request: dict[str, Any], seconds: float) -> Reply:
        # The free tokens of a minute come back all the time. Wait until there are enough.
        size = len(json.dumps(request)) / 3.5 + request.get("max_completion_tokens", 0)
        free = self._free + (self._clock() - self._seen) * TOKENS_PER_SECOND
        wait = max(0.0, (min(size, 7900) - free) / TOKENS_PER_SECOND)
        if wait >= seconds:
            problem = "waiting for free tokens would take longer than the run may"
            return Reply(raw=None, problem=problem, tokens_in=0, tokens_out=0)
        if wait:
            self._sleep(wait)
        status, headers, body = self._send(request, seconds - wait)
        headers = {name.lower(): value for name, value in headers.items()}
        self._seen = self._clock()
        self._free = float(headers.get("x-ratelimit-remaining-tokens") or 0)
        body = self._clean(body)
        limits = {k: v for k, v in headers.items() if "ratelimit" in k}
        raw = {
            "status": status,
            "waited_s": round(wait, 2),
            "limits": limits | {"retry-after": headers.get("retry-after")},
            "body": body,
        }
        return read(status, headers, body if isinstance(body, dict) else {}, raw)


def read(
    status: int, headers: Mapping[str, str], body: dict[str, Any], raw: JsonValue
) -> Reply:
    """What a status and a body mean. Nothing was used if Groq refused to begin."""
    nothing = {"tokens_in": 0, "tokens_out": 0}
    error = body.get("error")
    error = error if isinstance(error, dict) else {}
    problem = f"Groq answered {status} {error.get('code') or ''}".strip()
    if status == 200:
        return read_reply(headers, body, raw)
    if status == 429:
        wait = float(headers.get("retry-after") or 20)
        if wait > LONGEST_WAIT:
            return Reply(raw=raw, problem=DAILY_LIMIT, **nothing)
        return Reply(raw=raw, problem=problem, again="same", wait=wait, **nothing)
    if status >= 500:
        return Reply(raw=raw, problem=problem, again="same", wait=20)
    if error.get("code") in ("tool_use_failed", "output_parse_failed"):
        # The model did answer, and Groq does not say how many tokens that took.
        if message := understand(error):
            return usable(message, raw=raw)
        return Reply(raw=raw, problem=problem, again="changed")
    if status == 0:
        return Reply(raw=raw, problem=NO_REPLY)
    return Reply(raw=raw, problem=problem, **nothing)


def read_reply(
    headers: Mapping[str, str], body: dict[str, Any], raw: JsonValue
) -> Reply:
    usage = body.get("usage") or {}
    known = {
        "raw": raw,
        "tokens_in": usage.get("prompt_tokens"),
        "tokens_out": usage.get("completion_tokens"),
    }
    if any(headers.get(name) != value for name, value in FREE_LIMITS.items()):
        problem = "the limits are not those of the free plan"
        return Reply(problem=problem, **known)
    if body.get("model") != MODEL.name:
        return Reply(problem="another model answered", **known)
    try:
        return usable(body["choices"][0]["message"], **known)
    except (KeyError, IndexError, TypeError, AttributeError, ValidationError):
        return Reply(problem="Groq gave a reply in an unknown form", **known)
