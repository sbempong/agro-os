"""Customer action domain service — extracted from routes/transactions.py."""
import asyncio
import logging
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.models.models import (
    CooperativeMembership as Farmer,
    Transaction,
    TransactionStatus,
    TransactionType,
)
from app.schemas.schemas import DuesCollectResponse
from app.services.transaction_finalizer import finalize_transaction, status_lookup

CUSTOMER_ACTION_TTL = timedelta(minutes=15)
INITIATING_ACTION_TTL = timedelta(minutes=2)
PROCESSING_ACTION_TTL = timedelta(minutes=2)
STALE_CHECK_LIMIT = 10
STALE_CHECK_TIMEOUT_SECONDS = 5
logger = logging.getLogger(__name__)


async def reconcile_stale_customer_actions(
    db: Session,
    *,
    farmer_id: int | None = None,
    cooperative_id: int | None = None,
    limit: int = STALE_CHECK_LIMIT,
) -> dict[int, str]:
    """Reconcile expired ambiguous payment actions with the provider.

    Webhooks remain the primary completion path. This recovery path only
    transitions a payment from provider-confirmed terminal status. Pending
    provider results retain the action and extend its short retry window;
    provider failures leave local state unchanged.

    Callers are waiting on this, so each call checks at most ``limit``
    payments, the longest overdue first; the next call takes the rest. The
    provider is asked about all of them at once, while the session, which must
    not be shared between tasks, is only used before and after.
    """
    query = db.query(Transaction).filter(
        Transaction.status == TransactionStatus.pending,
        Transaction.customer_action.in_(("initiating", "processing_otp")),
        Transaction.provider_payment_ref.is_not(None),
        Transaction.action_expires_at.is_not(None),
        Transaction.action_expires_at <= datetime.utcnow(),
    )
    if farmer_id is not None:
        query = query.filter(Transaction.farmer_id == farmer_id)
    if cooperative_id is not None:
        query = query.join(Farmer, Transaction.farmer_id == Farmer.id).filter(
            Farmer.cooperative_id == cooperative_id
        )
    stale = query.order_by(Transaction.action_expires_at, Transaction.id).limit(limit).all()
    if not stale:
        return {}

    transaction_ids = [tx.id for tx in stale]
    lookups = [status_lookup(db, tx) for tx in stale]
    db.commit()  # Do not hold a transaction open during the provider calls.
    answers = await asyncio.gather(
        *(asyncio.wait_for(lookup(), STALE_CHECK_TIMEOUT_SECONDS) for lookup in lookups),
        return_exceptions=True,
    )

    outcomes: dict[int, str] = {}
    for transaction_id, answer in zip(transaction_ids, answers, strict=True):
        if isinstance(answer, BaseException):
            logger.error(
                "Provider status lookup failed for stale transaction %s",
                transaction_id,
                exc_info=answer,
            )
            outcomes[transaction_id] = "error"
            continue
        if answer.get("unavailable"):
            outcomes[transaction_id] = "error"
            continue
        result = finalize_transaction(
            db,
            transaction_id,
            status=answer.get("status") or "pending",
            amount=answer.get("amount"),
        )
        if result.outcome in ("pending", "amount_mismatch"):
            extend_stale_action(db, transaction_id)
        outcomes[transaction_id] = (
            "error"
            if result.outcome == "amount_mismatch"
            else result.transaction.status.value
        )
    return outcomes


def extend_stale_action(db: Session, transaction_id: int) -> None:
    """Wait a little longer before asking about this payment again."""
    db.query(Transaction).filter(
        Transaction.id == transaction_id,
        Transaction.status == TransactionStatus.pending,
        Transaction.customer_action.in_(("initiating", "processing_otp")),
    ).update(
        {Transaction.action_expires_at: datetime.utcnow() + INITIATING_ACTION_TTL},
        synchronize_session=False,
    )
    db.commit()


def expire_customer_actions(
    db: Session,
    *,
    farmer_id: int | None = None,
    cooperative_id: int | None = None,
    loan_id: int | None = None,
    transaction_type: TransactionType | None = None,
) -> int:
    """Mark elapsed customer actions failed while retaining an expired label.

    The payer may still have approved the prompt: a success confirmed later
    completes the transaction all the same.
    """
    now = datetime.utcnow()
    query = db.query(Transaction).filter(
        Transaction.status == TransactionStatus.pending,
        Transaction.customer_action.in_(("otp", "approval")),
        Transaction.action_expires_at.is_not(None),
        Transaction.action_expires_at <= now,
    )
    if farmer_id is not None:
        query = query.filter(Transaction.farmer_id == farmer_id)
    if cooperative_id is not None:
        query = query.join(Farmer, Transaction.farmer_id == Farmer.id).filter(
            Farmer.cooperative_id == cooperative_id
        )
    if loan_id is not None:
        query = query.filter(Transaction.loan_id == loan_id)
    if transaction_type is not None:
        query = query.filter(Transaction.transaction_type == transaction_type)
    expired = query.with_for_update().all()
    for tx in expired:
        tx.status = TransactionStatus.failed
        tx.customer_action = "expired"
    if expired:
        db.commit()
    return len(expired)


def pending_customer_actions(
    *,
    farmer: Farmer,
    db: Session,
) -> list[Transaction]:
    """Return unexpired payment actions owned by a phone-resolved membership."""
    expire_customer_actions(db, farmer_id=farmer.id)
    return (
        db.query(Transaction)
        .filter(
            Transaction.farmer_id == farmer.id,
            Transaction.status == TransactionStatus.pending,
            Transaction.customer_action.in_(
                ("initiating", "otp", "processing_otp", "approval")
            ),
            Transaction.action_expires_at > datetime.utcnow(),
        )
        .order_by(Transaction.created_at.desc())
        .all()
    )


async def resume_dues_customer_action(
    *,
    transaction: Transaction,
    farmer: Farmer,
    otp_code: str,
    db: Session,
) -> DuesCollectResponse:
    """Resume an OTP-gated dues request from the payer's phone channel."""
    from fastapi import HTTPException
    now = datetime.utcnow()
    claimed = (
        db.query(Transaction)
        .filter(
            Transaction.id == transaction.id,
            Transaction.farmer_id == farmer.id,
            Transaction.transaction_type == TransactionType.dues,
            Transaction.status == TransactionStatus.pending,
            Transaction.customer_action == "otp",
            Transaction.action_expires_at > now,
        )
        .update(
            {
                Transaction.customer_action: "processing_otp",
                Transaction.action_expires_at: now + PROCESSING_ACTION_TTL,
            },
            synchronize_session=False,
        )
    )
    db.commit()
    if claimed != 1:
        raise HTTPException(
            status_code=409,
            detail="Payment verification is already processing or unavailable",
        )
    transaction = (
        db.query(Transaction).filter(Transaction.id == transaction.id).one()
    )
    from app.services.dues_service import run_dues_collect
    return await run_dues_collect(
        farmer=farmer,
        amount=transaction.amount,
        channel=transaction.channel or "13",
        description=transaction.description,
        external_ref=transaction.provider_payment_ref,
        otp_code=otp_code,
        db=db,
        initiation_channel=transaction.initiation_channel,
    )
