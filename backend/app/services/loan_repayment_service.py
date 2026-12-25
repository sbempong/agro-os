"""Loan repayment domain service.

Owns farmer-initiated repayment (collection) including OTP resumption and
provider reconciliation. Shared by the HTTP routes and every USSD gateway; it
never imports from ``app.routes``.
"""
import logging
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from app.models.models import (
    CooperativeMembership as Farmer,
    Loan,
    LoanStatus,
    Transaction,
    TransactionStatus,
    TransactionType,
)
from app.services.communications_service import CommunicationsService
from app.services.customer_action_service import (
    CUSTOMER_ACTION_TTL,
    INITIATING_ACTION_TTL,
    PROCESSING_ACTION_TTL,
    expire_customer_actions,
    extend_stale_action,
)
from app.services.loan_ledger import (
    cooperative_account,
    latest_loan_transaction,
    loan_transaction_description,
    repay_external_ref,
)
from app.services.providers.factory import get_payment_provider
from app.services.settlement_ledger import loan_payout_in_flight
from app.services.transaction_finalizer import check_transaction

logger = logging.getLogger(__name__)

EARLIER_ATTEMPTS_CHECKED = 3

__all__ = [
    "resume_loan_repayment_customer_action",
    "start_farmer_loan_repayment",
]


async def _check_repayment(db: Session, *, loan_id: int, transaction_id: int) -> Loan:
    """Ask the provider about a repayment, record the answer, return the loan."""
    result = await check_transaction(db, transaction_id)
    loan = db.query(Loan).filter(Loan.id == loan_id).one()
    if loan.status == LoanStatus.repaid:
        return loan
    if result.transaction.status == TransactionStatus.failed:
        raise HTTPException(status_code=502, detail="Repayment collection failed reconciliation")
    if result.outcome == "amount_mismatch":
        raise HTTPException(
            status_code=502,
            detail="Repayment amount mismatch — loan remains disbursed",
        )
    if result.outcome == "pending":
        extend_stale_action(db, transaction_id)
        db.refresh(loan)
    return loan


async def _settle_earlier_attempts(db: Session, *, loan_id: int) -> None:
    """Find out whether an attempt we gave up on was paid after all.

    Covers prompts that expired here, and attempts left pending by versions
    that did not record what the payer had to do next.
    """
    abandoned = or_(
        and_(
            Transaction.status == TransactionStatus.failed,
            Transaction.customer_action == "expired",
        ),
        and_(
            Transaction.status == TransactionStatus.pending,
            Transaction.customer_action == "none",
        ),
    )
    earlier = [
        transaction_id
        for (transaction_id,) in db.query(Transaction.id)
        .filter(
            Transaction.loan_id == loan_id,
            Transaction.transaction_type == TransactionType.repayment,
            Transaction.provider_payment_ref.is_not(None),
            abandoned,
        )
        .order_by(Transaction.id.desc())
        .limit(EARLIER_ATTEMPTS_CHECKED)
        .all()
    ]
    for transaction_id in earlier:
        result = await check_transaction(db, transaction_id)
        if result.provider_status == "unavailable":
            raise HTTPException(
                status_code=503,
                detail="Your earlier payment could not be checked. Try again shortly.",
            )
        if result.transaction.status == TransactionStatus.completed:
            return
        db.query(Transaction).filter(
            Transaction.id == transaction_id,
            Transaction.status == TransactionStatus.pending,
            Transaction.customer_action == "none",
        ).update(
            {
                Transaction.status: TransactionStatus.failed,
                Transaction.customer_action: "expired",
            },
            synchronize_session=False,
        )
        db.commit()


async def start_farmer_loan_repayment(
    *,
    loan_id: int,
    farmer: Farmer,
    db: Session,
    initiation_channel: str,
):
    """Start a repayment selected by the authenticated farmer's phone channel."""
    loan = db.query(Loan).filter(
        Loan.id == loan_id,
        Loan.farmer_id == farmer.id,
    ).first()
    if not loan:
        raise HTTPException(status_code=404, detail="Loan not found")
    if loan.status == LoanStatus.repaid:
        return loan
    if loan.status != LoanStatus.disbursed:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot repay loan in '{loan.status}' state. Must be 'disbursed'.",
        )

    provider = get_payment_provider()
    account_number = cooperative_account(farmer, db)

    expire_customer_actions(db, loan_id=loan.id)
    await _settle_earlier_attempts(db, loan_id=loan_id)
    loan = (
        db.query(Loan)
        .filter(Loan.id == loan_id)
        .populate_existing()
        .with_for_update()
        .one()
    )
    if loan.status == LoanStatus.repaid:
        return loan
    if loan_payout_in_flight(db, loan_id) is not None:
        raise HTTPException(
            status_code=409,
            detail="This loan is already being repaid from your produce sale.",
        )
    existing_tx = latest_loan_transaction(db, loan=loan, transaction_type=TransactionType.repayment)
    if existing_tx and existing_tx.status == TransactionStatus.pending:
        if existing_tx.customer_action == "otp":
            return loan
        if (
            existing_tx.customer_action in ("initiating", "processing_otp")
            and existing_tx.action_expires_at
            and existing_tx.action_expires_at > datetime.utcnow()
        ):
            return loan
        return await _check_repayment(
            db, loan_id=loan_id, transaction_id=existing_tx.id
        )

    ext_ref = repay_external_ref(loan.id)
    tx = Transaction(
        farmer_id=loan.farmer_id,
        loan_id=loan.id,
        transaction_type=TransactionType.repayment,
        amount=loan.amount,
        currency=loan.currency,
        status=TransactionStatus.pending,
        provider_payment_ref=ext_ref,
        payer_phone=farmer.phone,
        description=loan_transaction_description(loan.id, TransactionType.repayment),
        initiation_channel=initiation_channel,
        customer_action="initiating",
        action_expires_at=datetime.utcnow() + INITIATING_ACTION_TTL,
    )
    db.add(tx)
    db.commit()
    db.refresh(tx)

    # Preserve ambiguous attempts for status reconciliation: if this raises, a
    # retry must never generate a fresh reference until this one is terminal.
    payment_result = await provider.initiate_payment(
        payer_phone=farmer.phone,
        amount=loan.amount,
        currency=loan.currency,
        external_ref=ext_ref,
        reference=f"Loan repayment #{loan.id}",
        account_number=account_number,
    )

    db.expire_all()
    # Loan before transaction, in the order finalize_transaction locks them.
    loan = db.query(Loan).filter(Loan.id == loan_id).with_for_update().one()
    tx = (
        db.query(Transaction)
        .filter(Transaction.id == tx.id)
        .with_for_update()
        .one()
    )
    if tx.status == TransactionStatus.completed or loan.status == LoanStatus.repaid:
        return loan

    if payment_result.get("outcome_unknown"):
        # The prompt may have reached the payer. Keep the attempt so its status
        # is checked before anything else is charged.
        db.commit()
        return loan

    if not payment_result["success"] and not payment_result.get("verification_required"):
        tx.status = TransactionStatus.failed
        tx.customer_action = "none"
        tx.action_expires_at = None
        db.commit()
        raise HTTPException(
            status_code=502,
            detail=f"Repayment collection failed: {payment_result['message']}",
        )

    tx.customer_action = (
        "otp" if payment_result.get("verification_required") else "approval"
    )
    tx.action_expires_at = datetime.utcnow() + CUSTOMER_ACTION_TTL
    db.commit()

    if payment_result.get("verification_required"):
        try:
            await CommunicationsService().send_payment_action_required(
                farmer=farmer,
                amount=loan.amount,
                reference=tx.provider_payment_ref,
                db=db,
                sent_by=None,
            )
        except Exception as exc:
            logger.warning(
                "Could not send repayment-action SMS for transaction %s: %s",
                tx.id,
                exc,
            )
        return loan

    return await _check_repayment(db, loan_id=loan_id, transaction_id=tx.id)


async def resume_loan_repayment_customer_action(
    *,
    transaction: Transaction,
    farmer: Farmer,
    otp_code: str,
    db: Session,
) -> Loan:
    """Resume an OTP-gated loan repayment from the payer's USSD session."""
    now = datetime.utcnow()
    locked_transaction = (
        db.query(Transaction)
        .filter(
            Transaction.id == transaction.id,
            Transaction.farmer_id == farmer.id,
        )
        .with_for_update()
        .first()
    )
    if not locked_transaction:
        raise HTTPException(status_code=404, detail="Pending payment not found")
    if locked_transaction.transaction_type != TransactionType.repayment:
        raise HTTPException(status_code=409, detail="Pending payment is not a repayment")
    if (
        locked_transaction.status != TransactionStatus.pending
        or locked_transaction.customer_action != "otp"
    ):
        raise HTTPException(status_code=409, detail="Repayment is not awaiting OTP")
    if (
        not locked_transaction.action_expires_at
        or locked_transaction.action_expires_at <= now
    ):
        locked_transaction.status = TransactionStatus.failed
        locked_transaction.customer_action = "expired"
        db.commit()
        raise HTTPException(status_code=410, detail="Repayment verification has expired")

    loan = (
        db.query(Loan)
        .filter(Loan.id == locked_transaction.loan_id, Loan.farmer_id == farmer.id)
        .first()
    )
    if not loan or loan.status != LoanStatus.disbursed:
        raise HTTPException(status_code=409, detail="Loan is not awaiting repayment")

    locked_transaction.customer_action = "processing_otp"
    locked_transaction.action_expires_at = now + PROCESSING_ACTION_TTL
    db.commit()

    transaction_id = locked_transaction.id
    ext_ref = locked_transaction.provider_payment_ref or repay_external_ref(loan.id)
    provider = get_payment_provider()
    account_number = cooperative_account(farmer, db)
    payment_result = await provider.initiate_payment(
        payer_phone=farmer.phone,
        amount=loan.amount,
        currency=loan.currency,
        external_ref=ext_ref,
        otpcode=otp_code,
        reference=f"Loan repayment #{loan.id}",
        account_number=account_number,
    )

    db.expire_all()
    transaction = (
        db.query(Transaction)
        .filter(Transaction.id == transaction_id)
        .with_for_update()
        .one()
    )
    loan = db.query(Loan).filter(Loan.id == loan.id).first()
    if transaction.status == TransactionStatus.completed:
        return loan

    if payment_result.get("outcome_unknown"):
        db.commit()
        return loan

    if not payment_result["success"] and not payment_result.get("verification_required"):
        transaction.status = TransactionStatus.failed
        transaction.customer_action = "none"
        transaction.action_expires_at = None
        db.commit()
        raise HTTPException(
            status_code=502,
            detail=f"Repayment verification failed: {payment_result['message']}",
        )

    if payment_result.get("verification_required"):
        transaction.customer_action = "otp"
        transaction.action_expires_at = datetime.utcnow() + CUSTOMER_ACTION_TTL
        db.commit()
        return loan

    transaction.customer_action = "approval"
    transaction.action_expires_at = datetime.utcnow() + CUSTOMER_ACTION_TTL
    db.commit()

    return await _check_repayment(
        db, loan_id=loan.id, transaction_id=transaction_id
    )
