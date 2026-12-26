"""The private answer to a case. It must never be stored in the case folder."""

from typing import Literal, Self

from pydantic import Field, model_validator

from rootcase.case import StrictModel, Text


class Label(StrictModel):
    case_id: Text
    mechanism: Text | None
    trigger: Text | None
    expected_verdict: Literal["diagnosed", "healthy", "insufficient_evidence"]
    reference_evidence: list[Text]
    # The practice labels of M0 do not have these.
    trigger_evidence: Text | None = None  # The ID of the record that shows the trigger.
    harmed: list[Text] | None = None  # Order IDs, by the ledger and k6.
    # Something happened too close to a limit to tell.
    harmed_unclear: list[Text] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_diagnosed_is_complete(self) -> Self:
        if self.expected_verdict == "diagnosed" and not (
            self.mechanism and self.trigger and self.reference_evidence
        ):
            raise ValueError(
                "a diagnosed case needs a mechanism, a trigger and reference evidence"
            )
        return self
