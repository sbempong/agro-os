from dataclasses import asdict
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database.db import get_db
from app.models.models import Cooperative, User
from app.models.wage_payout import WagePayout
from app.schemas.wage_payout import (
    PayoutResolution,
    PayrollHistoryResponse,
    PayrollPeriod,
    PayrollSummaryItem,
    PayrollSummaryResponse,
    WagePayoutResponse,
)
from app.services import entitlements, payroll_service
from app.services.auth_service import (
    enforce_cooperative_scope,
    get_current_user,
    require_roles,
)
from app.services.organization_guards import require_solo_farm
from app.services.payroll_calculation import period_lines

router = APIRouter(prefix="/payroll", tags=["payroll"])


def _solo_farm(db: Session, cooperative_id: int) -> Cooperative:
    """Enough for wages already approved: they are owed even if the plan lapses."""
    coop = db.query(Cooperative).filter(Cooperative.id == cooperative_id).first()
    require_solo_farm(coop)
    return coop


def _require_payroll(db: Session, cooperative_id: int) -> None:
    entitlements.assert_feature(db, _solo_farm(db, cooperative_id), "payroll")


def _actor(user: User | None) -> str:
    return str(user.id) if user else "system"


@router.get("/summary", response_model=PayrollSummaryResponse)
def payroll_summary(
    cooperative_id: int = Query(...),
    period_start: date = Query(...),
    period_end: date = Query(...),
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_current_user),
):
    enforce_cooperative_scope(current_user, cooperative_id)
    _require_payroll(db, cooperative_id)

    lines = period_lines(
        db,
        cooperative_id=cooperative_id,
        period_start=period_start,
        period_end=period_end,
    )
    return PayrollSummaryResponse(
        period_start=period_start,
        period_end=period_end,
        total_workers=len(lines),
        total_gross=round(sum(line.gross_amount for line in lines), 2),
        items=[PayrollSummaryItem.model_validate(asdict(line)) for line in lines],
    )


@router.post("/approve", response_model=list[WagePayoutResponse], status_code=201)
def approve_payroll(
    data: PayrollPeriod,
    cooperative_id: int = Query(...),
    db: Session = Depends(get_db),
    current_user: User | None = Depends(require_roles("admin", "farm_owner", "farm_manager")),
):
    enforce_cooperative_scope(current_user, cooperative_id)
    _require_payroll(db, cooperative_id)

    try:
        return payroll_service.approve_period(
            db,
            cooperative_id=cooperative_id,
            period_start=data.period_start,
            period_end=data.period_end,
            approved_by=current_user.id if current_user else None,
        )
    except payroll_service.PayrollPeriodConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/disburse", response_model=list[WagePayoutResponse])
async def disburse_payroll(
    data: PayrollPeriod,
    cooperative_id: int = Query(...),
    db: Session = Depends(get_db),
    current_user: User | None = Depends(require_roles("admin", "farm_owner")),
):
    enforce_cooperative_scope(current_user, cooperative_id)
    _solo_farm(db, cooperative_id)

    results = await payroll_service.disburse_period(
        db,
        cooperative_id=cooperative_id,
        period_start=data.period_start,
        period_end=data.period_end,
    )
    if not results:
        raise HTTPException(status_code=404, detail="No approved payouts found for this period")
    return results


@router.post("/reconcile", response_model=list[WagePayoutResponse])
async def reconcile_payroll(
    data: PayrollPeriod,
    cooperative_id: int = Query(...),
    db: Session = Depends(get_db),
    current_user: User | None = Depends(require_roles("admin", "farm_owner")),
):
    """Check payouts still in ``processing`` with the provider. Sends no money."""
    enforce_cooperative_scope(current_user, cooperative_id)
    _solo_farm(db, cooperative_id)
    return await payroll_service.reconcile_period(
        db,
        cooperative_id=cooperative_id,
        period_start=data.period_start,
        period_end=data.period_end,
    )


@router.post("/retry", response_model=list[WagePayoutResponse])
async def retry_payroll(
    data: PayrollPeriod,
    cooperative_id: int = Query(...),
    db: Session = Depends(get_db),
    current_user: User | None = Depends(require_roles("admin", "farm_owner")),
):
    """Send the period's failed payouts again."""
    enforce_cooperative_scope(current_user, cooperative_id)
    _solo_farm(db, cooperative_id)
    results = await payroll_service.retry_failed_period(
        db,
        cooperative_id=cooperative_id,
        period_start=data.period_start,
        period_end=data.period_end,
        actor=_actor(current_user),
    )
    if not results:
        raise HTTPException(status_code=404, detail="No failed payouts found for this period")
    return results


@router.post("/payouts/{payout_id}/resolve", response_model=WagePayoutResponse)
async def resolve_payout(
    payout_id: int,
    data: PayoutResolution,
    cooperative_id: int = Query(...),
    db: Session = Depends(get_db),
    current_user: User | None = Depends(require_roles("admin", "farm_owner")),
):
    """Settle a payout stuck in ``processing`` by hand. Sends no money."""
    enforce_cooperative_scope(current_user, cooperative_id)
    _solo_farm(db, cooperative_id)
    try:
        return await payroll_service.resolve_payout(
            db,
            cooperative_id=cooperative_id,
            payout_id=payout_id,
            outcome=data.outcome,
            reason=data.reason,
            actor=_actor(current_user),
        )
    except payroll_service.PayoutNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except payroll_service.PayoutResolutionRefused as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/history", response_model=list[PayrollHistoryResponse])
def payroll_history(
    cooperative_id: int = Query(...),
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_current_user),
):
    enforce_cooperative_scope(current_user, cooperative_id)
    _solo_farm(db, cooperative_id)

    periods = (
        db.query(
            WagePayout.period_start,
            WagePayout.period_end,
            WagePayout.status,
            func.count(WagePayout.id).label("total_workers"),
            func.sum(WagePayout.gross_amount).label("total_gross"),
            func.max(WagePayout.paid_at).label("paid_at"),
        )
        .filter(WagePayout.cooperative_id == cooperative_id)
        .group_by(WagePayout.period_start, WagePayout.period_end, WagePayout.status)
        .order_by(WagePayout.period_start.desc())
        .all()
    )

    result = []
    for period in periods:
        payouts = (
            db.query(WagePayout)
            .filter(
                WagePayout.cooperative_id == cooperative_id,
                WagePayout.period_start == period.period_start,
                WagePayout.period_end == period.period_end,
                WagePayout.status == period.status,
            )
            .all()
        )
        result.append(
            PayrollHistoryResponse(
                period_start=period.period_start,
                period_end=period.period_end,
                status=period.status,
                total_workers=period.total_workers,
                total_gross=float(period.total_gross or 0),
                paid_at=period.paid_at,
                payouts=[WagePayoutResponse.model_validate(p) for p in payouts],
            )
        )

    return result
