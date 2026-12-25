"""Wage payroll approval and payout.

Money safety rules:

* A payout is moved to ``processing`` and committed *before* the transfer is
  sent, so a second request can never send it again.
* It leaves ``processing`` only on a definite answer. A timeout is not a
  failure: the worker may already have the money, so the payout stays in
  ``processing`` until the provider confirms what happened.
* A failed payout is retried under a new reference, and only after asking the
  provider about the previous one.
"""

import json
import logging
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy.orm import Session

from app.models.models import AdminAuditLog, Cooperative
from app.models.wage_payout import PayoutStatus, WagePayout
from app.models.worker import Worker
from app.services.communications_service import CommunicationsService
from app.services.loan_ledger import disburse_external_ref, provider_amount_matches
from app.services.payroll_calculation import period_lines
from app.services.providers.factory import get_payment_provider

logger = logging.getLogger(__name__)

UNCONFIRMED_REASON = (
    "Transfer not confirmed yet. The worker may already have been paid: "
    "check the status before paying them another way."
)


class PayrollPeriodConflict(ValueError):
    """The period shares days with payroll that was already approved."""


class PayoutNotFound(LookupError):
    pass


class PayoutResolutionRefused(ValueError):
    """The payout cannot be settled by hand, or not with that outcome."""


def approve_period(
    db: Session,
    *,
    cooperative_id: int,
    period_start: date,
    period_end: date,
    approved_by: int | None,
) -> list[WagePayout]:
    """Create one approved payout per worker for a period not yet approved.

    Workers who are owed nothing get no payout, so no empty transfer is sent.
    """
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
            worker_id=line.worker_id,
            period_start=period_start,
            period_end=period_end,
            total_hours=line.total_hours,
            total_shifts=line.total_shifts,
            wage_rate=line.wage_rate,
            pay_type=line.pay_type,
            gross_amount=line.gross_amount,
            status=PayoutStatus.approved,
            approved_by=approved_by,
            approved_at=datetime.utcnow(),
        )
        for line in period_lines(
            db,
            cooperative_id=cooperative_id,
            period_start=period_start,
            period_end=period_end,
        )
        if line.gross_amount > 0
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


def _audit(
    db: Session, payout: WagePayout, *, actor: str, action: str, **details
) -> None:
    """Add an audit entry; the caller commits it with the change it describes."""
    db.add(
        AdminAuditLog(
            cooperative_id=payout.cooperative_id,
            actor_id=actor,
            action=action,
            resource_type="wage_payout",
            resource_id=str(payout.id),
            details=json.dumps(details),
        )
    )


def _claim(
    db: Session, payout_id: int, *, retry_of: str | None = None, actor: str | None = None
) -> tuple[WagePayout, str | None]:
    """Reserve a payout for sending; return it and the phone to pay.

    Takes approved payouts, or failed ones when ``actor`` retries them.
    ``retry_of`` is the failed reference the caller checked with the provider.
    The phone is None when there is nothing to send.
    """
    payout = _lock(db, payout_id)
    retrying = actor is not None
    if retrying:
        claimable = (
            payout.status == PayoutStatus.failed
            and payout.provider_payment_ref == retry_of
        )
    else:
        claimable = payout.status == PayoutStatus.approved
    if not claimable:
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
    if retrying or not payout.provider_payment_ref:
        payout.provider_payment_ref = disburse_external_ref(payout.id)
    if retrying:
        _audit(
            db,
            payout,
            actor=actor,
            action="wage_payout.retried",
            previous_reference=retry_of,
            reference=payout.provider_payment_ref,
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


@dataclass(frozen=True)
class _ProviderAnswer:
    status: str = "pending"  # completed, failed or pending
    reason: str | None = None
    answered: bool = False  # the provider replied about this transfer
    money_moved: bool = False  # sent or still being sent, whatever the amount


async def _ask_provider(db: Session, provider, payout_id: int) -> _ProviderAnswer:
    """Ask what happened to the payout's latest transfer. Changes nothing."""
    payout = db.query(WagePayout).filter(WagePayout.id == payout_id).one()
    reference, expected = payout.provider_payment_ref, float(payout.gross_amount)
    db.commit()  # Do not hold a transaction open during the provider call.
    try:
        result = await provider.transfer_status(reference=reference, id_type="1")
    except Exception:
        logger.exception("Status check failed for wage payout %s", payout_id)
        return _ProviderAnswer()
    status, amount = result.get("status", "pending"), result.get("amount")
    if status == "completed" and not provider_amount_matches(expected, amount):
        logger.error(
            "Wage payout %s amount mismatch: expected=%s received=%s",
            payout_id,
            expected,
            amount,
        )
        return _ProviderAnswer(
            reason=f"Provider reports amount {amount or 'missing'}, "
            f"expected GHS {expected:.2f}.",
            answered=True,
            money_moved=True,
        )
    return _ProviderAnswer(
        status=status,
        reason=result.get("message"),
        answered=status != "pending" or bool(result.get("answered")),
        money_moved=status == "completed" or bool(result.get("in_progress")),
    )


async def _check_and_settle(
    db: Session, provider, payout_id: int
) -> tuple[WagePayout, bool]:
    """Ask the provider what happened to a processing payout and record it."""
    answer = await _ask_provider(db, provider, payout_id)
    return _settle(db, payout_id, answer.status, answer.reason)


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


async def _retry(
    db: Session, provider, payout_id: int, actor: str
) -> tuple[WagePayout, bool]:
    payout = db.query(WagePayout).filter(WagePayout.id == payout_id).one()
    previous = payout.provider_payment_ref
    if previous:
        # A transfer marked failed, by the provider or by hand, may still have
        # gone through. Sending again would then pay the worker twice.
        answer = await _ask_provider(db, provider, payout_id)
        if answer.money_moved or not answer.answered:
            payout = _lock(db, payout_id)
            unchanged = (
                payout.status == PayoutStatus.failed
                and payout.provider_payment_ref == previous
            )
            if unchanged and answer.money_moved:
                payout.status = PayoutStatus.processing
            elif unchanged:
                payout.failure_reason = (
                    "Not sent again: the earlier transfer could not be checked. "
                    "Try again later."
                )
            db.commit()
            if unchanged and answer.money_moved:
                return _settle(db, payout_id, answer.status, answer.reason)
            return payout, False
    payout, phone = _claim(db, payout_id, retry_of=previous, actor=actor)
    if not phone:
        return payout, False
    return await _send(db, provider, payout, phone)


async def retry_failed_period(
    db: Session,
    *,
    cooperative_id: int,
    period_start: date,
    period_end: date,
    actor: str,
) -> list[WagePayout]:
    """Send failed payouts in the period again, each under a new reference."""
    provider = get_payment_provider()
    results: list[WagePayout] = []
    paid: list[WagePayout] = []
    for payout_id in _payout_ids(
        db,
        cooperative_id=cooperative_id,
        period_start=period_start,
        period_end=period_end,
        status=PayoutStatus.failed,
    ):
        payout, newly_paid = await _retry(db, provider, payout_id, actor)
        if newly_paid:
            paid.append(payout)
        results.append(payout)
    await _notify_paid(db, paid)
    return results


async def resolve_payout(
    db: Session,
    *,
    cooperative_id: int,
    payout_id: int,
    outcome: str,
    reason: str,
    actor: str,
) -> WagePayout:
    """Settle a stuck payout by hand, unless the provider knows better."""
    payout = (
        db.query(WagePayout)
        .filter(
            WagePayout.id == payout_id, WagePayout.cooperative_id == cooperative_id
        )
        .first()
    )
    if payout is None:
        raise PayoutNotFound("Payout not found")
    if payout.status != PayoutStatus.processing:
        raise PayoutResolutionRefused("Only a payout in processing can be resolved")
    reference = payout.provider_payment_ref

    answer = await _ask_provider(db, get_payment_provider(), payout_id)
    if not answer.answered:
        raise PayoutResolutionRefused(
            "The payment provider could not be asked about this transfer. "
            "Try again later."
        )
    if outcome == "paid" and answer.status == "failed":
        raise PayoutResolutionRefused(
            "The provider says this transfer failed. Use Check status to update it."
        )
    if outcome == "failed" and answer.money_moved:
        raise PayoutResolutionRefused(
            "The provider says this transfer was sent or is still in progress. "
            "Use Check status to update it."
        )

    payout = _lock(db, payout_id)
    if (
        payout.status != PayoutStatus.processing
        or payout.provider_payment_ref != reference
    ):
        db.commit()
        raise PayoutResolutionRefused("This payout has just been updated. Reload it.")
    if outcome == "paid":
        payout.status = PayoutStatus.paid
        payout.paid_at = datetime.utcnow()
        payout.failure_reason = None
    else:
        payout.status = PayoutStatus.failed
        payout.failure_reason = f"Marked failed by hand: {reason}"
    _audit(
        db,
        payout,
        actor=actor,
        action=f"wage_payout.marked_{outcome}",
        reason=reason,
        reference=reference,
        provider_status=answer.status,
        provider_message=answer.reason,
    )
    db.commit()
    return payout
