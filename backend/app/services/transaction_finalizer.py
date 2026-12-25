"""The one place a provider answer changes a ledger transaction.

Webhooks, status checks and the request that started a payment can all learn
the outcome, in any order. Each of them calls ``finalize_transaction``, which
locks the affected rows and applies the result once.

* Only a definite answer changes anything. Pending, unknown and unreachable
  leave the transaction as it was.
* A success must carry the expected amount.
* A success is accepted even after the transaction was recorded as failed or
  expired, because the money did move. When that leaves someone paid or charged
  twice, a ``payment.needs_review`` audit entry says so.
"""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.models import (
    AdminAuditLog,
    Cooperative,
    Loan,
    LoanStatus,
    SettlementLine,
    SettlementLineStatus,
    SettlementRun,
    Transaction,
    TransactionStatus,
    TransactionType,
)
from app.services.loan_ledger import (
    loan_transaction_description,
    provider_amount_matches,
    transaction_loan_id,
)
from app.services.providers.factory import get_payment_provider
from app.services.settlement_ledger import (
    complete_line,
    lock_settlement,
    money,
    refresh_rollups,
)
from app.services.trust_score_service import TrustScoreService

logger = logging.getLogger(__name__)

PAYOUT_TYPES = (TransactionType.payout, TransactionType.settlement_payout)


@dataclass
class FinalizeResult:
    """What ``finalize_transaction`` did.

    ``outcome`` is ``completed`` or ``failed`` when this call changed the
    transaction, otherwise ``unchanged`` (already final), ``pending`` or
    ``amount_mismatch``. ``provider_status`` is set by ``check_transaction``
    and is ``unavailable`` when the provider could not be asked.
    """

    outcome: str
    transaction: Transaction
    review: str | None = None
    provider_status: str | None = None
    provider_message: str | None = None


def refresh_trust_score(db: Session, farmer_id: int) -> None:
    """Recalculate a score. The payment stands even if this fails."""
    try:
        TrustScoreService.calculate_trust_score(farmer_id, db)
    except Exception:
        db.rollback()
        logger.exception("Trust score recalculation failed for farmer %s", farmer_id)


def _lock(
    db: Session, transaction_id: int
) -> tuple[Transaction, Loan | None, SettlementRun | None, SettlementLine | None]:
    """Lock the loan or settlement first, then the transaction, as payouts do."""
    db.flush()  # Locking re-reads the rows, which would drop unsaved changes.
    tx = db.query(Transaction).filter(Transaction.id == transaction_id).one()
    loan = settlement = line = None
    loan_id = transaction_loan_id(tx)
    if loan_id is not None:
        loan = (
            db.query(Loan)
            .filter(Loan.id == loan_id, Loan.farmer_id == tx.farmer_id)
            .populate_existing()
            .with_for_update()
            .first()
        )
    if tx.settlement_line_id is not None:
        run_id = (
            db.query(SettlementLine.settlement_run_id)
            .filter(SettlementLine.id == tx.settlement_line_id)
            .scalar()
        )
        settlement = lock_settlement(db, run_id)
        line = (
            db.query(SettlementLine)
            .filter(SettlementLine.id == tx.settlement_line_id)
            .populate_existing()
            .with_for_update()
            .one()
        )
    tx = (
        db.query(Transaction)
        .filter(Transaction.id == transaction_id)
        .populate_existing()
        .with_for_update()
        .one()
    )
    return tx, loan, settlement, line


def _has_other_live_payout(db: Session, tx: Transaction) -> bool:
    """Whether another attempt at the same payout was or may still be paid."""
    if tx.settlement_line_id is not None:
        same_payout = Transaction.settlement_line_id == tx.settlement_line_id
    else:
        loan_id = transaction_loan_id(tx)
        if loan_id is None:
            return False
        same_payout = or_(
            Transaction.loan_id == loan_id,
            Transaction.description
            == loan_transaction_description(loan_id, TransactionType.payout),
        )
    return (
        db.query(Transaction.id)
        .filter(
            same_payout,
            Transaction.id != tx.id,
            Transaction.farmer_id == tx.farmer_id,
            Transaction.transaction_type == tx.transaction_type,
            Transaction.status.in_(
                (TransactionStatus.pending, TransactionStatus.completed)
            ),
        )
        .first()
        is not None
    )


def _complete_repayment(loan: Loan, newly_completed: bool) -> str | None:
    if loan.status == LoanStatus.disbursed:
        loan.status = LoanStatus.repaid
        loan.repaid_at = datetime.utcnow()
    elif newly_completed:
        return (
            f"Repayment received for loan #{loan.id}, which was already "
            f"{loan.status.value}. The member may be owed a refund."
        )
    return None


def _complete_loan_payout(
    db: Session, tx: Transaction, loan: Loan, newly_completed: bool
) -> str | None:
    previous_status = loan.status
    if loan.status == LoanStatus.approved:
        loan.status = LoanStatus.disbursed
        loan.provider_transfer_ref = (
            tx.provider_transfer_ref or tx.provider_payment_ref
        )
        loan.disbursed_at = loan.disbursed_at or datetime.utcnow()
    if not newly_completed:
        return None
    if _has_other_live_payout(db, tx):
        return (
            f"Loan #{loan.id} has more than one payout that was or may be paid. "
            "The member may have been paid twice."
        )
    if previous_status != LoanStatus.approved:
        return (
            f"Payout completed for loan #{loan.id}, which was "
            f"{previous_status.value}. The money has left the wallet."
        )
    return None


def _complete_settlement_payout(
    db: Session,
    tx: Transaction,
    settlement: SettlementRun,
    line: SettlementLine,
    newly_completed: bool,
) -> str | None:
    if line.paid_at is None:
        complete_line(db, settlement, line)
    if not newly_completed:
        return None
    if _has_other_live_payout(db, tx):
        return (
            f"Settlement line #{line.id} has more than one payout that was or "
            "may be paid. The member may have been paid twice."
        )
    if money(tx.amount) != money(line.net_amount):
        return (
            f"Settlement line #{line.id} was paid GHS {money(tx.amount)} but is "
            f"now worth GHS {money(line.net_amount)}."
        )
    return None


def finalize_transaction(
    db: Session,
    transaction_id: int,
    *,
    status: str,
    amount=None,
    reason: str | None = None,
) -> FinalizeResult:
    """Apply a provider answer to a transaction and everything it settles."""
    tx, loan, settlement, line = _lock(db, transaction_id)
    if status not in ("completed", "failed"):
        db.commit()
        return FinalizeResult("pending", tx)
    # A failure may omit the amount; a success may not.
    if (
        tx.status != TransactionStatus.completed
        and (status == "completed" or amount)
        and not provider_amount_matches(tx.amount, amount)
    ):
        logger.error(
            "Amount mismatch for transaction %s: expected=%s received=%s",
            tx.id,
            tx.amount,
            amount,
        )
        if line is not None and line.paid_at is None:
            line.last_error = "Provider amount mismatch"
        db.commit()
        return FinalizeResult("amount_mismatch", tx)

    if status == "failed":
        # Older webhooks failed the transaction without updating its line.
        stuck = (
            tx.status == TransactionStatus.failed
            and line is not None
            and line.status == SettlementLineStatus.processing
            and not _has_other_live_payout(db, tx)
        )
        if tx.status != TransactionStatus.pending and not stuck:
            db.commit()
            return FinalizeResult("unchanged", tx)
        tx.status = TransactionStatus.failed
        tx.customer_action = "none"
        tx.action_expires_at = None
        if line is not None:
            if line.paid_at is None:
                line.status = SettlementLineStatus.failed
                line.last_error = reason or "Provider marked transfer failed"
            refresh_rollups(db, settlement, tx.disbursement_batch_id)
        db.commit()
        return FinalizeResult("unchanged" if stuck else "failed", tx)

    newly_completed = tx.status != TransactionStatus.completed
    recorded_as_failed = tx.status == TransactionStatus.failed
    if newly_completed:
        tx.status = TransactionStatus.completed
        tx.customer_action = "none"
        tx.action_expires_at = None
    db.flush()

    review = None
    if line is not None:
        review = _complete_settlement_payout(db, tx, settlement, line, newly_completed)
        refresh_rollups(db, settlement, tx.disbursement_batch_id)
    elif loan is not None and tx.transaction_type == TransactionType.payout:
        review = _complete_loan_payout(db, tx, loan, newly_completed)
    elif loan is not None and tx.transaction_type == TransactionType.repayment:
        review = _complete_repayment(loan, newly_completed)

    if review or recorded_as_failed:
        db.add(
            AdminAuditLog(
                cooperative_id=tx.farmer.cooperative_id,
                actor_id="system",
                action="payment.needs_review" if review else "payment.late_success",
                resource_type="transaction",
                resource_id=str(tx.id),
                details=review
                or "The provider confirmed a payment recorded as failed or expired.",
            )
        )
    farmer_id = tx.farmer_id
    db.commit()
    if review:
        logger.error("Transaction %s needs review: %s", transaction_id, review)
    if newly_completed and tx.transaction_type != TransactionType.payout:
        refresh_trust_score(db, farmer_id)
    return FinalizeResult("completed" if newly_completed else "unchanged", tx, review)


def status_lookup(db: Session, tx: Transaction) -> Callable[[], Awaitable[dict]]:
    """Build a provider status call that no longer needs the session.

    Several of these can therefore run at once for one session.
    """
    provider = get_payment_provider()
    own_ref, provider_ref = tx.provider_payment_ref, tx.provider_transfer_ref
    if tx.transaction_type not in PAYOUT_TYPES:
        wallet = (
            db.query(Cooperative.wallet_account_id)
            .filter(Cooperative.id == tx.farmer.cooperative_id)
            .scalar()
        )
        account = provider.resolve_account_number(wallet)

        async def payment_lookup() -> dict:
            return await provider.payment_status(
                external_ref=own_ref, account_number=account
            )

        return payment_lookup

    # Payouts always leave the platform wallet. Id type 1 is our reference and
    # 2 is the provider's own transaction id.
    account = provider.resolve_account_number(None)
    if own_ref is None:
        # Older loan payouts kept whichever reference they had in one column.
        lookups = [(provider_ref, "1"), (provider_ref, "2")]
    elif provider_ref and provider_ref != own_ref:
        lookups = [(provider_ref, "2")]
    else:
        lookups = [(own_ref, "1")]

    async def transfer_lookup() -> dict:
        result: dict = {}
        for reference, id_type in lookups:
            result = await provider.transfer_status(
                reference=reference, account_number=account, id_type=id_type
            )
            if result.get("status") in ("completed", "failed"):
                break
        return result

    return transfer_lookup


async def check_transaction(db: Session, transaction_id: int) -> FinalizeResult:
    """Ask the provider what happened to a transaction and record the answer."""
    tx = db.query(Transaction).filter(Transaction.id == transaction_id).one()
    lookup = status_lookup(db, tx)
    db.commit()  # Do not hold a transaction open during the provider call.
    try:
        answer = await lookup()
    except Exception:
        logger.exception("Status check failed for transaction %s", transaction_id)
        answer = {"unavailable": True}
    db.expire_all()
    status = answer.get("status") or "pending"
    result = finalize_transaction(
        db, transaction_id, status=status, amount=answer.get("amount")
    )
    result.provider_status = "unavailable" if answer.get("unavailable") else status
    result.provider_message = (answer.get("raw") or {}).get("message")
    return result


async def send_payout(
    db: Session, transaction_id: int, *, reference: str, account_number: str | None
) -> FinalizeResult:
    """Send the transfer for a committed pending payout.

    Only a definite refusal fails the payout. A timeout stays pending, because
    the member may already have the money.
    """
    tx = db.query(Transaction).filter(Transaction.id == transaction_id).one()
    request = {
        "receiver_phone": tx.payee_phone,
        "amount": tx.amount,
        "currency": tx.currency,
        "external_ref": tx.provider_payment_ref,
        "reference": reference,
        "account_number": account_number,
    }
    db.commit()
    try:
        transfer = await get_payment_provider().initiate_transfer(**request)
    except Exception:
        logger.exception("Transfer outcome unknown for transaction %s", transaction_id)
        transfer = {"success": False, "outcome_unknown": True}
    db.expire_all()
    if transfer.get("success"):
        tx = (
            db.query(Transaction)
            .filter(Transaction.id == transaction_id)
            .with_for_update()
            .one()
        )
        tx.provider_transfer_ref = (
            tx.provider_transfer_ref or transfer.get("provider_transfer_ref")
        )
        try:
            db.commit()
        except IntegrityError:
            # The money is on its way, and our own reference still finds it.
            db.rollback()
            logger.exception(
                "Provider reused a transfer id for transaction %s", transaction_id
            )
        return FinalizeResult("pending", tx)
    if transfer.get("outcome_unknown"):
        tx = db.query(Transaction).filter(Transaction.id == transaction_id).one()
        return FinalizeResult("pending", tx)
    message = transfer.get("message") or "Transfer initiation failed"
    result = finalize_transaction(
        db, transaction_id, status="failed", reason=message
    )
    result.provider_message = message
    return result
