"""What stands between a model and everything else. Plain code that trusts no reply.

A Run is one investigation of one case. It is the only way from a model to a tool, and
from a reply to an answer. It cannot say whether the evidence supports an answer.
"""

import json
import time
from collections.abc import Callable, Mapping
from typing import Annotated, Any, Literal, NoReturn, Self

from pydantic import (
    Field,
    PositiveInt,
    ValidationError,
    model_validator,
)

from rootcase.case import Case, StrictModel, Text
from rootcase.detector import detect
from rootcase.rules import CauseName
from rootcase.tools import TOOLS, EvidenceTools, word

# Every other field is refused: some of them let a provider use tools of its own.
REQUEST_FIELDS = {
    "model",
    "messages",
    "temperature",
    "reasoning_effort",
    "max_completion_tokens",
    "tools",
    "tool_choice",
}


# --- What a run may use

Dollars = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class Limits(StrictModel, frozen=True):
    """The largest run of M2 took 11 requests, 8 tool calls, 30,847 tokens and 208 s."""

    requests: PositiveInt = 12
    tool_calls: PositiveInt = 20
    tool_bytes: PositiveInt = 40_000  # Of all outputs. One has at most 4,000.
    tokens: PositiveInt = 60_000
    seconds: PositiveInt = 600
    dollars: Dollars = 0.0


class Model(StrictModel, frozen=True):
    """The only model a run may ask, and its price. Free must be stated as 0."""

    name: Text
    dollars_in: Dollars  # Per million tokens.
    dollars_out: Dollars

    def dollars(self, tokens_in: int, tokens_out: int) -> float:
        return (tokens_in * self.dollars_in + tokens_out * self.dollars_out) / 1e6


class RunEnded(Exception):
    """Nothing more may be sent or asked. The reason is also in Run.ended."""


# --- What a model may answer: PLAN.md section 5


class Reference(StrictModel):
    evidence_id: Text
    kind: Literal["direct", "circumstantial"]


class ClaimedCause(StrictModel):
    name: CauseName
    description: Text
    trigger: Text  # The evidence ID of the change that began it.
    evidence_for: Annotated[list[Reference], Field(min_length=1)]
    evidence_against: list[Reference]


class Answer(StrictModel):
    verdict: Literal["diagnosed", "healthy", "insufficient_evidence"]
    causes: Annotated[list[ClaimedCause], Field(max_length=3)]
    evidence: list[Reference]
    missing_checks: list[Text]
    next_step: Text

    @model_validator(mode="after")
    def check_causes(self) -> Self:
        if (self.verdict == "diagnosed") != bool(self.causes):
            raise ValueError("causes and verdict do not fit together")
        return self

    @property
    def cited(self) -> set[str]:
        references = list(self.evidence)
        for cause in self.causes:
            references += cause.evidence_for + cause.evidence_against
        ids = {reference.evidence_id for reference in references}
        return ids | {cause.trigger for cause in self.causes}


class CheckedAnswer(StrictModel):
    """An answer, or why there is none.

    An answer here has the right format, and the model was shown every record it cites.
    That a record exists does not mean that it supports the answer. Nobody checked that.
    """

    answer: Answer | None = None
    problem: str | None = None
    support: Literal["not checked"] = "not checked"


# --- One investigation


def definitions() -> list[dict[str, Any]]:
    """The evidence tools, in the form in which a chat model is offered tools."""
    return [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": tool.description,
                "parameters": tool.schema,
            },
        }
        for name, tool in TOOLS.items()
    ]


def not_approved(request: Mapping[str, Any], model: Model) -> str | None:
    if unknown := sorted(set(request) - REQUEST_FIELDS):
        return f"unknown field {word(unknown[0])}"
    if request.get("model") != model.name:
        return "another model"
    ours = definitions()
    if any(tool not in ours for tool in request.get("tools") or []):
        return "a tool that is not ours"
    longest = request.get("max_completion_tokens")
    if type(longest) is not int or longest < 1:
        return "no limit for the length of the reply"
    return None


class Run:
    """The limits are looked at before each step. After the end nothing is possible."""

    def __init__(
        self,
        case: Case,
        model: Model,
        limits: Limits | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._tools = EvidenceTools(case)
        self._clock, self._began = clock, clock()
        self._held = 0.0
        self.model = model
        self.limits = limits or Limits()
        self.used: dict[str, float] = dict.fromkeys(Limits.model_fields, 0)
        self.shown: set[str] = set()  # The IDs of all records the model has seen.
        self.flagged: list[str] = []
        self.ended: str | None = None

    def _end(self, reason: str) -> NoReturn:
        self.ended = reason
        raise RunEnded(reason)

    def _limit(self, name: str) -> NoReturn:
        self._end(f"limit reached: {getattr(self.limits, name)} {name}")

    def _go_on(self) -> None:
        if self.ended:
            raise RunEnded(self.ended)
        self.used["seconds"] = round(self._clock() - self._began, 3)
        for name in ("seconds", "tokens"):
            if self.used[name] >= getattr(self.limits, name):
                self._limit(name)

    def _use(self, **amounts: float) -> None:
        """Count them all, or end the run before any of them is used."""
        for name, amount in amounts.items():
            if self.used[name] + amount > getattr(self.limits, name):
                self._limit(name)
        for name, amount in amounts.items():
            self.used[name] += amount

    def before_request(self, request: Mapping[str, Any]) -> float:
        """Allow this request to be sent, or end the run. Returns the seconds left.

        A token is at least one byte, so the size gives the highest possible price. It is
        held back until the reply says the real one, or for good if none arrives.
        """
        self._go_on()
        if problem := not_approved(request, self.model):
            self._end(f"request not approved: {problem}")
        size = len(json.dumps(request).encode())
        highest = self.model.dollars(size, request["max_completion_tokens"])
        self._use(requests=1, dollars=highest)
        self._held = highest
        return self.limits.seconds - self.used["seconds"]

    def after_reply(
        self, message: Mapping[str, Any], tokens_in: int, tokens_out: int
    ) -> None:
        self.used["tokens"] += tokens_in + tokens_out
        self.used["dollars"] += self.model.dollars(tokens_in, tokens_out) - self._held
        self._held = 0.0
        if message.get("executed_tools"):
            self._end("the provider ran a tool of its own")

    def call(self, name: object, arguments: object) -> str:
        """Run one evidence tool. A wrong request counts, and is refused in words."""
        self._go_on()
        self._use(tool_calls=1)
        output = self._tools.call(name, arguments)
        # Recorded text has no "<" left, so it cannot end this mark.
        text = f"<evidence>\n{output.text}\n</evidence>"
        self._use(tool_bytes=len(text.encode()))
        self.shown.update(output.evidence_ids)
        self.flagged += [line for line in output.flagged if line not in self.flagged]
        return text

    def check(self, text: str) -> CheckedAnswer:
        """Read the final reply. A bad one is refused with a reason, never repaired."""
        if self.ended:
            return CheckedAnswer(problem=f"the run ended: {self.ended}")
        try:
            answer = Answer.model_validate_json(text)
        except ValidationError as error:
            first = error.errors(include_input=False, include_url=False)[0]
            where = ".".join(word(part) for part in first["loc"]) or "the start"
            return CheckedAnswer(
                problem=f"the format is wrong at {where}: {first['msg']}"
            )
        if problem := self._wrong(answer):
            return CheckedAnswer(problem=problem)
        return CheckedAnswer(answer=answer)

    def _wrong(self, answer: Answer) -> str | None:
        if not answer.cited:
            return "it cites no record"
        if unknown := sorted(answer.cited - self.shown):
            named = ", ".join(word(id_) for id_ in unknown[:5])
            more = f" and {len(unknown) - 5} more" if len(unknown) > 5 else ""
            return f"it cites records that were not shown: {named}{more}"
        if answer.verdict == "healthy":
            seen = detect(self._tools.case)
            if seen.status == "harm":
                ids = ", ".join(citation.evidence_id for citation in seen.evidence)
                return f"it says healthy, but the request metrics show harm: {ids}"
        return None
