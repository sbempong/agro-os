"""Platform fee sweep from a cooperative wallet after a member payment."""

import logging

from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.models import AdminAuditLog, Transaction
from app.services.providers.factory import get_payment_provider

logger = logging.getLogger(__name__)


def fee_reference(transaction_id: int) -> str:
    """Return the same provider-safe numeric reference for a payment every time.

    The provider can then refuse a second sweep, and staff can look one up.
    """
    return f"99{transaction_id:010d}"


async def sweep_platform_fee(db: Session, transaction_id: int) -> None:
    """Move the platform's share of a completed payment to the platform wallet.

    Only cooperatives with their own wallet owe a sweep. A failed one is kept
    in the audit log, because nothing retries it.
    """
    tx = db.query(Transaction).filter(Transaction.id == transaction_id).one()
    cooperative = tx.farmer.cooperative
    if not cooperative or not cooperative.wallet_account_id:
        return
    fee = round(float(tx.amount) * get_settings().platform_fee_percent / 100, 2)
    if fee <= 0:
        return

    cooperative_id = cooperative.id
    wallet = cooperative.wallet_account_id
    currency = cooperative.currency or "GHS"
    reference = fee_reference(transaction_id)
    db.commit()
    provider = get_payment_provider()
    try:
        result = await provider.internal_transfer(
            receiver_account=provider.resolve_account_number(None),
            amount=fee,
            currency=currency,
            external_ref=reference,
            reference=f"Platform fee for payment #{transaction_id}",
            from_account_number=wallet,
        )
    except Exception as exc:
        logger.exception("Platform fee sweep failed for transaction %s", transaction_id)
        result = {"success": False, "outcome_unknown": True, "message": str(exc)}
    if result.get("success"):
        logger.info("Swept GHS %.2f fee from cooperative %s", fee, cooperative_id)
        return

    unknown = bool(result.get("outcome_unknown"))
    logger.error(
        "Platform fee sweep %s for transaction %s: %s",
        "unconfirmed" if unknown else "refused",
        transaction_id,
        result.get("message"),
    )
    db.add(
        AdminAuditLog(
            cooperative_id=cooperative_id,
            actor_id="system",
            action=(
                "platform_fee.unconfirmed" if unknown else "platform_fee.failed"
            ),
            resource_type="transaction",
            resource_id=str(transaction_id),
            details=(
                f"amount={fee:.2f};reference={reference};"
                f"reason={result.get('message') or 'unknown'}"
            ),
        )
    )
    db.commit()
