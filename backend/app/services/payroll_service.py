"""Wage payroll approval and payout.

Money safety rules:

* A payout is moved to ``processing`` and committed *before* the transfer is
  sent, so a second request can never send it again.
* It leaves ``processing`` only on a definite answer. A timeout is not a
  failure: the worker may already have the money, so the payout stays in
  ``processing`` until the provider confirms what happened.
"""

import logging
from datetime import date, datetime

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.models import Cooperative
from app.models.wage_payout import PayoutStatus, WagePayout
from app.models.worker import Worker
from app.models.worker_attendance import WorkerAttendance
from app.services.communications_service import CommunicationsService
from app.services.loan_ledger import disburse_external_ref, provider_amount_matches
from app.services.providers.factory import get_payment_provider

logger = logging.getLogger(__name__)

UNCONFIRMED_REASON = (
    "Transfer not confirmed yet. The worker may already have been paid: "
    "check the status before paying them another way."
)


class PayrollPeriodConflict(ValueError):
    """The period shares days with payroll that was already approved."""


def period_totals(
    db: Session, *, cooperative_id: int, period_start: date, period_end: date
) -> list:
    """Hours and shifts per worker for the period."""
    return (
        db.query(
            WorkerAttendance.worker_id,
            Worker.name,
            Worker.phone,
            Worker.wage_rate,
            func.coalesce(func.sum(WorkerAttendance.hours_worked), 0).label(
                "total_hours"
            ),
            func.count(WorkerAttendance.id).label("total_shifts"),
        )
        .join(
            Worker,
            (WorkerAttendance.worker_id == Worker.id)
            & (WorkerAttendance.cooperative_id == Worker.cooperative_id),
        )
        .filter(
            WorkerAttendance.cooperative_id == cooperative_id,
            WorkerAttendance.date >= period_start,
            WorkerAttendance.date <= period_end,
        )
        .group_by(
            WorkerAttendance.worker_id, Worker.name, Worker.phone, Worker.wage_rate
        )
        .all()
    )


def approve_period(
    db: Session,
    *,
    cooperative_id: int,
    period_start: date,
    period_end: date,
    approved_by: int | None,
) -> list[WagePayout]:
    """Create one approved payout per worker for a period not yet approved."""
    # Serialises approvals for this farm, so two requests cannot both pass the
    # overlap check below.
    db.query(Cooperative.id).filter(
        Cooperative.id == cooperative_id
    ).with_for_update().one()

    existing = (
        db.query(WagePayout)
        .filter(
            WagePayout.cooperative_id == cooperative_id,
            WagePayout.period_start <= period_end,
            WagePayout.period_end >= period_start,
        )
        .order_by(WagePayout.period_start)
        .first()
    )
    if existing:
        if (existing.period_start, existing.period_end) == (period_start, period_end):
            raise PayrollPeriodConflict("Payroll already approved for this period")
        raise PayrollPeriodConflict(
            f"These dates overlap payroll already approved for "
            f"{existing.period_start} to {existing.period_end}. "
            "Choose dates outside that period."
        )

    payouts = [
        WagePayout(
            cooperative_id=cooperative_id,
            worker_id=row.worker_id,
            period_start=period_start,
            period_end=period_end,
            total_hours=float(row.total_hours),
            total_shifts=row.total_shifts,
            wage_rate=float(row.wage_rate),
            gross_amount=round(float(row.total_hours) * float(row.wage_rate), 2),
            status=PayoutStatus.approved,
            approved_by=approved_by,
            approved_at=datetime.utcnow(),
        )
        for row in period_totals(
            db,
            cooperative_id=cooperative_id,
            period_start=period_start,
            period_end=period_end,
        )
    ]
    db.add_all(payouts)
    db.commit()
    for payout in payouts:
        db.refresh(payout)
    return payouts


def _payout_ids(
    db: Session,
    *,
    cooperative_id: int,
    period_start: date,
    period_end: date,
    status: PayoutStatus,
) -> list[int]:
    return [
        payout_id
        for (payout_id,) in db.query(WagePayout.id)
        .filter(
            WagePayout.cooperative_id == cooperative_id,
            WagePayout.period_start == period_start,
            WagePayout.period_end == period_end,
            WagePayout.status == status,
        )
        .order_by(WagePayout.id)
        .all()
    ]


def _lock(db: Session, payout_id: int) -> WagePayout:
    return (
        db.query(WagePayout)
        .filter(WagePayout.id == payout_id)
        .populate_existing()
        .with_for_update()
        .one()
    )


def _claim(db: Session, payout_id: int) -> tuple[WagePayout, str | None]:
    """Reserve an approved payout for sending; return it and the phone to pay.

    The phone is None when there is nothing to send.
    """
    payout = _lock(db, payout_id)
    if payout.status != PayoutStatus.approved:
        db.commit()  # Another request got here first; release the lock.
        return payout, None
    worker = (
        db.query(Worker)
        .filter(
            Worker.id == payout.worker_id,
            Worker.cooperative_id == payout.cooperative_id,
        )
        .first()
    )
    if worker is None or not worker.phone:
        payout.status = PayoutStatus.failed
        payout.failure_reason = (
            "Worker not found" if worker is None else "Worker has no phone number"
        )
        db.commit()
        return payout, None
    payout.status = PayoutStatus.processing
    # Saved before sending so status checks can always find this transfer.
    payout.provider_payment_ref = (
        payout.provider_payment_ref or disburse_external_ref(payout.id)
    )
    payout.failure_reason = None
    phone = worker.phone
    db.commit()
    return payout, phone


def _settle(
    db: Session, payout_id: int, status: str, reason: str | None = None
) -> tuple[WagePayout, bool]:
    """Record a provider answer. Returns the payout and whether it just got paid."""
    payout = _lock(db, payout_id)
    newly_paid = False
    if payout.status == PayoutStatus.processing:
        if status == "completed":
            payout.status = PayoutStatus.paid
            payout.paid_at = datetime.utcnow()
            payout.failure_reason = None
            newly_paid = True
        elif status == "failed":
            payout.status = PayoutStatus.failed
            payout.failure_reason = reason or "Transfer failed"
        else:
            payout.failure_reason = reason or UNCONFIRMED_REASON
    db.commit()
    return payout, newly_paid


async def _check_and_settle(
    db: Session, provider, payout_id: int
) -> tuple[WagePayout, bool]:
    """Ask the provider what happened to a processing payout and record it."""
    payout = db.query(WagePayout).filter(WagePayout.id == payout_id).one()
    reference, expected = payout.provider_payment_ref, float(payout.gross_amount)
    db.commit()  # Do not hold a transaction open during the provider call.
    try:
        result = await provider.transfer_status(reference=reference, id_type="1")
    except Exception:
        logger.exception("Status check failed for wage payout %s", payout_id)
        return _settle(db, payout_id, "pending")
    status, amount = result.get("status", "pending"), result.get("amount")
    if status == "completed" and not provider_amount_matches(expected, amount):
        logger.error(
            "Wage payout %s amount mismatch: expected=%s received=%s",
            payout_id,
            expected,
            amount,
        )
        return _settle(
            db,
            payout_id,
            "pending",
            f"Provider reports amount {amount or 'missing'}, "
            f"expected GHS {expected:.2f}.",
        )
    return _settle(db, payout_id, status, result.get("message"))


async def _send(
    db: Session, provider, payout: WagePayout, phone: str
) -> tuple[WagePayout, bool]:
    payout_id = payout.id
    amount, reference = payout.gross_amount, payout.provider_payment_ref
    db.commit()
    try:
        transfer = await provider.initiate_transfer(
            receiver_phone=phone,
            amount=amount,
            reference=f"Wage payout #{payout_id}",
            external_ref=reference,
        )
    except Exception:
        logger.exception("Transfer outcome unknown for wage payout %s", payout_id)
        transfer = {"success": False, "outcome_unknown": True}
    if not transfer.get("success") and not transfer.get("outcome_unknown"):
        return _settle(db, payout_id, "failed", transfer.get("message"))
    # Accepted is not the same as delivered, and unknown may well be paid.
    return await _check_and_settle(db, provider, payout_id)


async def _notify_paid(db: Session, payouts: list[WagePayout]) -> None:
    communications = CommunicationsService()
    for payout in payouts:
        try:
            await communications.send_single_sms(
                recipient=payout.worker.phone,
                message=(
                    f"Payment of GHS {payout.gross_amount:.2f} for "
                    f"{payout.period_start} to {payout.period_end} has been sent "
                    f"to your mobile money wallet."
                ),
                db=db,
                cooperative_id=payout.cooperative_id,
            )
        except Exception:
            # The payment stands whether or not the SMS goes out.
            logger.exception("Payment SMS failed for wage payout %s", payout.id)


async def disburse_period(
    db: Session, *, cooperative_id: int, period_start: date, period_end: date
) -> list[WagePayout]:
    """Send every approved payout in the period at most once."""
    provider = get_payment_provider()
    results: list[WagePayout] = []
    paid: list[WagePayout] = []
    for payout_id in _payout_ids(
        db,
        cooperative_id=cooperative_id,
        period_start=period_start,
        period_end=period_end,
        status=PayoutStatus.approved,
    ):
        payout, phone = _claim(db, payout_id)
        if phone:
            payout, newly_paid = await _send(db, provider, payout, phone)
            if newly_paid:
                paid.append(payout)
        results.append(payout)
    await _notify_paid(db, paid)
    return results


async def reconcile_period(
    db: Session, *, cooperative_id: int, period_start: date, period_end: date
) -> list[WagePayout]:
    """Re-check processing payouts with the provider. Never sends money."""
    provider = get_payment_provider()
    results: list[WagePayout] = []
    paid: list[WagePayout] = []
    for payout_id in _payout_ids(
        db,
        cooperative_id=cooperative_id,
        period_start=period_start,
        period_end=period_end,
        status=PayoutStatus.processing,
    ):
        payout, newly_paid = await _check_and_settle(db, provider, payout_id)
        if newly_paid:
            paid.append(payout)
        results.append(payout)
    await _notify_paid(db, paid)
    return results
