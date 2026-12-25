"""Loan disbursement domain service.

Owns the payout flow (initiate transfer, reconcile provider status). Loan and
transaction state changes go through ``transaction_finalizer``. HTTP routes and USSD adapters call into this module; it
never imports from ``app.routes``.
"""
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.models import (
    CooperativeMembership as Farmer,
    Loan,
    LoanStatus,
    Transaction,
    TransactionStatus,
    TransactionType,
)
from app.schemas.schemas import LoanDisbursementStatus
from app.services.loan_ledger import (
    latest_loan_transaction,
    loan_transaction_description,
    unused_payout_reference,
)
from app.services.providers.factory import get_payment_provider
from app.services.transaction_finalizer import (
    FinalizeResult,
    check_transaction,
    finalize_transaction,
    send_payout,
)


def disbursement_status_response(
    loan: Loan,
    payout: Transaction | None,
) -> LoanDisbursementStatus:
    payout_status = payout.status.value if payout else "none"
    return LoanDisbursementStatus(
        loan_id=loan.id,
        loan_status=loan.status,
        payout_status=payout_status,
        transfer_reference=(
            (payout.provider_transfer_ref or payout.provider_payment_ref)
            if payout
            else None
        )
        or loan.provider_transfer_ref,
        can_cancel=loan.status in (LoanStatus.requested, LoanStatus.approved)
        and (payout is None or payout.status == TransactionStatus.failed),
        can_retry=loan.status == LoanStatus.approved
        and payout is not None
        and payout.status == TransactionStatus.failed,
    )


def _raise_on_amount_mismatch(result: FinalizeResult) -> None:
    if result.outcome == "amount_mismatch":
        raise HTTPException(
            status_code=502,
            detail="Transfer amount mismatch — loan remains approved",
        )


def _sync_completed_payout(db: Session, payout: Transaction) -> None:
    """Mark the loan disbursed when its payout already completed."""
    finalize_transaction(db, payout.id, status="completed", amount=payout.amount)


async def reconcile_disbursement(*, loan: Loan, db: Session) -> tuple[Loan, Transaction | None]:
    """Reconcile the latest payout attempt with the provider and return (loan, payout)."""
    payout = latest_loan_transaction(db, loan=loan, transaction_type=TransactionType.payout)
    if payout is None:
        return loan, None
    if payout.status == TransactionStatus.completed and loan.status == LoanStatus.approved:
        _sync_completed_payout(db, payout)
    elif payout.status == TransactionStatus.pending and (
        payout.provider_payment_ref or payout.provider_transfer_ref
    ):
        _raise_on_amount_mismatch(await check_transaction(db, payout.id))
    db.refresh(loan)
    db.refresh(payout)
    return loan, payout


async def disburse_loan(*, loan: Loan, farmer: Farmer, db: Session) -> Loan:
    """Disburse an approved loan via the payment provider and record the payout.

    A payout whose outcome is unknown stays pending and is checked before any
    new attempt, so a retry can never pay the member twice.

    The caller is responsible for authorization, scope checks and audit logging.
    """
    loan_id = loan.id
    provider = get_payment_provider()
    # Always disburse from the platform merchant wallet (MoMo-enabled), not an alternate coop wallet.
    account_number, wallet_error = await provider.resolve_verified_account(None)
    if wallet_error:
        raise HTTPException(status_code=502, detail=wallet_error)

    loan, payout = await reconcile_disbursement(loan=loan, db=db)
    if payout and payout.status == TransactionStatus.pending:
        return loan

    loan = (
        db.query(Loan)
        .filter(Loan.id == loan_id)
        .populate_existing()
        .with_for_update()
        .one()
    )
    if loan.status == LoanStatus.disbursed:
        return loan
    if loan.status != LoanStatus.approved:
        raise HTTPException(
            status_code=409,
            detail=f"Loan changed to '{loan.status}' before payout could start.",
        )
    # Another request may have started a payout since the check above.
    latest_tx = latest_loan_transaction(
        db,
        loan=loan,
        transaction_type=TransactionType.payout,
        lock=True,
    )
    if latest_tx and latest_tx.status == TransactionStatus.pending:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="A payout is already processing. Reconcile it before retrying.",
        )
    if latest_tx and latest_tx.status == TransactionStatus.completed:
        _sync_completed_payout(db, latest_tx)
        return loan

    attempt = Transaction(
        farmer_id=farmer.id,
        loan_id=loan.id,
        transaction_type=TransactionType.payout,
        amount=loan.amount,
        currency=loan.currency,
        status=TransactionStatus.pending,
        provider_payment_ref=unused_payout_reference(db, loan.id),
        payee_phone=farmer.phone,
        description=loan_transaction_description(loan.id, TransactionType.payout),
    )
    db.add(attempt)
    db.commit()
    attempt_id = attempt.id

    sent = await send_payout(
        db,
        attempt_id,
        reference=f"AgroOS loan #{loan_id}",
        account_number=account_number,
    )
    if sent.outcome == "failed":
        raise HTTPException(
            status_code=502,
            detail=f"Transfer failed: {sent.provider_message}",
        )

    result = await check_transaction(db, attempt_id)
    _raise_on_amount_mismatch(result)
    if result.outcome == "failed":
        raise HTTPException(
            status_code=502,
            detail=result.provider_message
            or "The payment provider reversed the transfer. The loan remains approved and can be retried.",
        )
    db.refresh(loan)
    return loan
