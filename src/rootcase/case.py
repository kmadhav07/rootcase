"""The sealed case format, version 1. Every case file must match it exactly."""

from collections import Counter
from typing import Annotated, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    NonNegativeInt,
    model_validator,
)

# At least one character that is not a space, tab or newline.
Text = Annotated[str, Field(min_length=1, pattern=r"\S")]
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Currency = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]

# PLAN.md section 4, "Fact 2, state at cutoff".
OrderState = Literal[
    "needs_reconciliation",
    "charged_but_unconfirmed",
    "completed",
    "declined",
    "failed",
    "stuck",
    "in_progress",
]


class StrictModel(BaseModel):
    """Never guess: no type conversion and no unknown fields."""

    model_config = ConfigDict(strict=True, extra="forbid")


class Manifest(StrictModel):
    schema_version: Literal[1]
    case_id: Text
    environment: Text
    start: AwareDatetime
    cutoff: AwareDatetime
    checksums: dict[Text, Sha256]  # file name -> SHA-256
    item_counts: dict[Text, NonNegativeInt]  # file name -> number of items
    known_gaps: list[Text]

    @model_validator(mode="after")
    def check_window(self) -> Self:
        if self.cutoff <= self.start:
            raise ValueError("cutoff must be after start")
        return self


class Evidence(StrictModel):
    id: Text
    source: Literal["metric", "trace", "log", "deployment"]
    event_time: AwareDatetime
    service: Text
    revision: Text | None  # None means unknown, but it must be stated
    payload: dict[str, JsonValue]


class Impact(StrictModel):
    cohort_rule: Text
    as_of: AwareDatetime
    counts: dict[OrderState, dict[Currency, NonNegativeInt]]


class NotMeasured(StrictModel):
    """Nobody counted the affected orders. That is not the same as zero of them."""

    status: Literal["not_measured"]
    reason: Text


class Case(StrictModel):
    manifest: Manifest
    evidence: list[Evidence]
    impact: Impact

    @model_validator(mode="after")
    def check_evidence_ids(self) -> Self:
        counts = Counter(item.id for item in self.evidence)
        repeated = [id_ for id_, count in counts.items() if count > 1]
        if repeated:
            raise ValueError(f"duplicate evidence IDs: {', '.join(repeated)}")
        return self


class UnmeasuredCase(Case):
    impact: NotMeasured
