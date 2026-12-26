"""What both services agree a payment looks like."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

LARGEST = 2**63 - 1  # The most a PostgreSQL bigint can hold.


class Payment(BaseModel):
    """Strict, so 100.0, "100" and true are not accepted as amounts."""

    model_config = ConfigDict(strict=True, extra="forbid")

    amount_minor: int = Field(gt=0, le=LARGEST)  # 49900 INR is 499 rupees.
    currency: Literal["INR", "USD"]
    # A made-up card that says how the bank will answer. Never a real number.
    card: Literal["test_ok", "test_declined"]
