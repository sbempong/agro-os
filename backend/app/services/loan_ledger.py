"""Shared loan/ledger helpers used by the disbursement and repayment services."""
import re
import uuid

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.models import (
    Cooperative,
    CooperativeMembership as Farmer,
    Loan,
    Transaction,
    TransactionType,
)


def disburse_external_ref(loan_id: int) -> str:
    """Return the provider-safe numeric reference for each payout attempt.

    Some providers coerce alphanumeric references to ``0``, which makes separate
    attempts indistinguishable in their ledger. Keep this to 12 numeric digits.
    """
    loan_prefix = str(loan_id % 100).zfill(2)
    random_suffix = str(uuid.uuid4().int % 10_000_000_000).zfill(10)
    return f"{loan_prefix}{random_suffix}"


def unused_payout_reference(db: Session, record_id: int) -> str:
    """Return a payout reference that no transaction uses yet."""
    for _ in range(10):
        reference = disburse_external_ref(record_id)
        taken = (
            db.query(Transaction.id)
            .filter(
                or_(
                    Transaction.provider_payment_ref == reference,
                    Transaction.provider_transfer_ref == reference,
                )
            )
            .first()
        )
        if not taken:
            return reference
    raise RuntimeError("Could not generate an unused payout reference")


def repay_external_ref(loan_id: int) -> str:
    return f"agro-loan-repay-{loan_id}-{uuid.uuid4().hex[:8]}"


def provider_amount_matches(expected: float, provider_amount) -> bool:
    if provider_amount is None or provider_amount == "":
        return False
    try:
        return abs(float(provider_amount) - float(expected)) < 0.01
    except (TypeError, ValueError):
        return False


def cooperative_account(farmer: Farmer, db: Session) -> str | None:
    """Return the cooperative's provider wallet when configured."""
    cooperative = db.query(Cooperative).filter(Cooperative.id == farmer.cooperative_id).first()
    return cooperative.wallet_account_id if cooperative else None


def loan_transaction_description(loan_id: int, transaction_type: TransactionType) -> str:
    kind = "disbursement" if transaction_type == TransactionType.payout else "repayment"
    return f"Loan {kind} #{loan_id}"


def transaction_loan_id(tx: Transaction) -> int | None:
    """Return the loan a transaction belongs to.

    Rows written before ``loan_id`` existed name the loan in the description.
    """
    if tx.loan_id is not None:
        return tx.loan_id
    if tx.transaction_type not in (TransactionType.payout, TransactionType.repayment):
        return None
    match = re.fullmatch(r"Loan (?:disbursement|repayment) #(\d+)", tx.description or "")
    return int(match.group(1)) if match else None


def latest_loan_transaction(
    db: Session,
    *,
    loan: Loan,
    transaction_type: TransactionType,
    lock: bool = False,
) -> Transaction | None:
    query = (
        db.query(Transaction)
        .filter(
            Transaction.farmer_id == loan.farmer_id,
            Transaction.transaction_type == transaction_type,
            Transaction.description == loan_transaction_description(loan.id, transaction_type),
        )
        .order_by(Transaction.created_at.desc(), Transaction.id.desc())
    )
    if lock:
        query = query.with_for_update()
    return query.first()
