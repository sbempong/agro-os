"""Response contracts for the dashboard read endpoints."""

from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.schemas.schemas import (
    AttendanceResponse,
    FarmerResponse,
    LoanResponse,
    ProductionResponse,
    TransactionResponse,
)


class MemberTotals(BaseModel):
    total: int
    active: int
    joined_recently: int
    credit_eligible: int
    needs_review: int
    average_trust_score: float | None
    sms_reachable: int


class DuesTotals(BaseModel):
    collected_amount: float
    completed_count: int


class DashboardTransaction(TransactionResponse):
    member_name: str = ""


class DashboardLoan(LoanResponse):
    member_name: str = ""


class DashboardProduction(ProductionResponse):
    member_name: str = ""


class DashboardSummary(BaseModel):
    members: MemberTotals
    dues: DuesTotals
    top_members: list[FarmerResponse]
    review_members: list[FarmerResponse]
    recent_transactions: list[DashboardTransaction]


class MemberPage(BaseModel):
    items: list[FarmerResponse]
    total: int


class PaymentStats(BaseModel):
    collected_amount: float
    completed_count: int
    ussd_amount: float
    other_channel_amount: float


class TransactionPage(BaseModel):
    items: list[DashboardTransaction]
    total: int
    # Whole-cooperative figures; only computed with the first page.
    stats: PaymentStats | None = None


class LoanStats(BaseModel):
    disbursed_count: int
    disbursed_amount: float
    requested_count: int
    requested_amount: float


class LoanPage(BaseModel):
    items: list[DashboardLoan]
    total: int
    stats: LoanStats | None = None


class ProductionStats(BaseModel):
    actual_by_unit: dict[str, float]
    expected_by_unit: dict[str, float]
    top_product: str | None
    top_product_count: int


class ProductionPage(BaseModel):
    items: list[DashboardProduction]
    total: int
    stats: ProductionStats | None = None


class MeetingAttendanceEntry(BaseModel):
    farmer_id: int
    attended: bool = False


class MeetingAttendanceCreate(BaseModel):
    cooperative_id: int | None = None
    event_name: str = Field(min_length=1, max_length=200)
    event_date: datetime
    records: list[MeetingAttendanceEntry] = Field(min_length=1, max_length=20000)

    @field_validator("event_name")
    @classmethod
    def strip_event_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("event_name is required")
        return value

    @field_validator("records")
    @classmethod
    def reject_repeated_members(cls, value: list[MeetingAttendanceEntry]):
        if len({entry.farmer_id for entry in value}) != len(value):
            raise ValueError("Each member can only appear once per meeting")
        return value


class MeetingAttendanceResult(BaseModel):
    recorded: int
    present: int


class MemberAttendance(AttendanceResponse):
    member_name: str = ""


class MemberAttendancePage(BaseModel):
    items: list[MemberAttendance]
    total: int
