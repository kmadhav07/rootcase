"""The private answer to a case. It must never be stored in the case folder."""

from typing import Literal, Self

from pydantic import model_validator

from rootcase.case import StrictModel, Text


class Label(StrictModel):
    case_id: Text
    mechanism: Text | None
    trigger: Text | None
    expected_verdict: Literal["diagnosed", "healthy", "insufficient_evidence"]
    reference_evidence: list[Text]

    @model_validator(mode="after")
    def check_diagnosed_is_complete(self) -> Self:
        if self.expected_verdict == "diagnosed" and not (
            self.mechanism and self.trigger and self.reference_evidence
        ):
            raise ValueError(
                "a diagnosed case needs a mechanism, a trigger and reference evidence"
            )
        return self
