"""Payment domain service — processes normalized PaymentEvents."""
from sqlalchemy.orm import Session

from app.domain.payment_event import PaymentEvent
from app.models.models import Transaction
from app.services.transaction_finalizer import finalize_transaction

_LEDGER_STATUS = {
    "success": "completed",
    "failed": "failed",
    "pending": "pending",
}


def find_transaction(db: Session, event: PaymentEvent) -> Transaction | None:
    """Locate the ledger transaction for an event by our ref, then by the provider's id.

    ``provider_transfer_ref`` holds the provider's id for payouts, and our own
    reference on loan payouts made before it moved to ``provider_payment_ref``.
    """
    for candidate in (event.external_ref, event.provider_transaction_id):
        if not candidate:
            continue
        for column in (
            Transaction.provider_payment_ref,
            Transaction.provider_transfer_ref,
        ):
            tx = db.query(Transaction).filter(column == candidate).first()
            if tx:
                return tx
    return None


def process_payment_event(event: PaymentEvent, db: Session) -> dict:
    """Process a normalized payment event against the ledger.

    This is the domain entry point for all provider-agnostic payment
    processing. Webhook handlers normalize raw provider payloads into
    PaymentEvent objects and delegate here.
    """
    target_status = _LEDGER_STATUS.get(event.status)
    if target_status is None:
        return {"status": "ignored", "reason": f"Unhandled status: {event.status}"}

    tx = find_transaction(db, event)
    if not tx:
        return {"status": "ignored", "reason": "No transaction for reference"}
    if target_status == "pending":
        return {
            "status": "ignored",
            "transaction_id": tx.id,
            "reason": "Payment is still pending",
        }

    result = finalize_transaction(
        db, tx.id, status=target_status, amount=event.amount
    )
    if result.outcome == "unchanged":
        return {"status": "duplicate", "transaction_id": tx.id}
    if result.outcome == "amount_mismatch":
        return {"status": "amount_mismatch", "transaction_id": tx.id}
    return {
        "status": "processed",
        "transaction_id": tx.id,
        "new_status": result.transaction.status.value,
        "review": result.review,
    }
