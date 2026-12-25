from datetime import date, datetime
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, StringConstraints


class PayrollPeriod(BaseModel):
    period_start: date
    period_end: date


class PayoutResolution(BaseModel):
    """An owner's decision about a payout the provider never confirmed."""

    outcome: Literal["paid", "failed"]
    reason: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=5, max_length=500)
    ]


class PayrollSummaryItem(BaseModel):
    worker_id: int
    worker_name: str
    phone: str
    pay_type: str
    wage_rate: float
    total_hours: float
    total_shifts: int
    days_worked: int
    gross_amount: float
    warnings: list[str] = []


class PayrollSummaryResponse(BaseModel):
    period_start: date
    period_end: date
    total_workers: int
    total_gross: float
    items: list[PayrollSummaryItem]


class WagePayoutResponse(BaseModel):
    id: int
    cooperative_id: int
    worker_id: int
    period_start: date
    period_end: date
    total_hours: float
    total_shifts: int
    wage_rate: float
    pay_type: Optional[str] = None
    gross_amount: float
    status: str
    approved_by: Optional[int] = None
    approved_at: Optional[datetime] = None
    paid_at: Optional[datetime] = None
    provider_payment_ref: Optional[str] = None
    failure_reason: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


class PayrollHistoryResponse(BaseModel):
    period_start: date
    period_end: date
    status: str
    total_workers: int
    total_gross: float
    paid_at: Optional[datetime] = None
    payouts: list[WagePayoutResponse]
