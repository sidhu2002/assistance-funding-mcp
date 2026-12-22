"""Input and output models. Their JSON schemas are what tools/list publishes."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Status = Literal["pending", "approved", "rejected", "paid"]
Id = Field(min_length=1, max_length=64)


class Input(BaseModel):
    # extra="forbid": arguments such as role or nonprofit_id are refused, not ignored.
    # strict=True: a JSON number is never coerced into an amount string.
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class NoInput(Input):
    pass


class ListParticipantsInput(Input):
    query: str | None = Field(None, max_length=100, description="Optional text the name must contain.")


class CreateRequestInput(Input):
    participant_id: str = Id
    fund_id: str = Id
    purpose: str = Field(min_length=1, max_length=500, description="What the money is for.")
    amount: str = Field(
        pattern=r"^(0|[1-9][0-9]{0,8})(\.[0-9]{1,2})?$",
        description='USD as a string, at most two decimals, greater than zero. Example: "300.00".',
    )
    idempotency_key: str = Field(
        min_length=1,
        max_length=100,
        description="Client-chosen key. Reuse the same key when retrying the same submission.",
    )


class RequestIdInput(Input):
    request_id: str = Id


class RejectRequestInput(Input):
    request_id: str = Id
    reason: str | None = Field(None, max_length=500)


class ListRequestsInput(Input):
    status: Status | None = None
    fund_id: str | None = Field(None, min_length=1, max_length=64)
    participant_id: str | None = Field(None, min_length=1, max_length=64)
    limit: int = Field(50, ge=1, le=200)


class FundingSummaryInput(Input):
    fund_id: str | None = Field(None, min_length=1, max_length=64, description="Omit for all funds.")


class Participant(BaseModel):
    id: str
    full_name: str


class Fund(BaseModel):
    id: str
    name: str
    allocation_cents: int
    allocation: str
    committed_cents: int
    committed: str
    paid_cents: int
    paid: str
    available_cents: int
    available: str


class Request(BaseModel):
    id: str
    participant_id: str
    participant_name: str
    fund_id: str
    fund_name: str
    purpose: str
    amount_cents: int
    amount: str
    status: Status
    created_by: str
    created_at: str
    decided_by: str | None
    decided_at: str | None
    decision_reason: str | None
    paid_at: str | None


class Payment(BaseModel):
    id: str
    request_id: str
    amount_cents: int
    amount: str
    recorded_by: str
    recorded_at: str


class RequestCounts(BaseModel):
    pending: int
    approved: int
    rejected: int
    paid: int


class FundSummary(Fund):
    pending_cents: int = Field(description="Total of pending requests. Not reserved.")
    pending: str
    request_counts: RequestCounts


class Totals(BaseModel):
    allocation_cents: int
    allocation: str
    committed_cents: int
    committed: str
    paid_cents: int
    paid: str
    available_cents: int
    available: str


class ParticipantsOutput(BaseModel):
    participants: list[Participant]


class FundsOutput(BaseModel):
    funds: list[Fund]


class CreateRequestOutput(BaseModel):
    request: Request
    replayed: bool = Field(description="True when this idempotency key had already been used.")


class ApproveOutput(BaseModel):
    request: Request
    fund: Fund
    changed: bool = Field(description="False when the request was already approved.")


class RejectOutput(BaseModel):
    request: Request
    changed: bool


class PaymentOutput(BaseModel):
    request: Request
    payment: Payment
    fund: Fund
    changed: bool = Field(description="False when the payment had already been recorded.")


class RequestOutput(BaseModel):
    request: Request


class RequestsOutput(BaseModel):
    requests: list[Request]


class FundingSummaryOutput(BaseModel):
    funds: list[FundSummary]
    totals: Totals
