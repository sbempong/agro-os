"""Finance Transaction Routes"""

import logging
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database.db import get_db
from app.dependencies.cooperative_scope import CooperativeScope, require_cooperative_scope, resolve_cooperative_scope
from app.models.models import (
    AdminAuditLog,
    Cooperative,
    PaymentWebhookEvent,
    Transaction,
    TransactionStatus,
    TransactionType,
    User,
)
from app.models.models import (
    CooperativeMembership as Farmer,
)
from app.schemas.schemas import (
    DuesCollectRequest,
    DuesCollectResponse,
    PaymentLinkRequest,
    PaymentLinkResponse,
    PaymentWebhookEventResponse,
    TransactionCreate,
    TransactionResponse,
    TransactionStatusUpdate,
)
from app.services.auth_service import (
    enforce_cooperative_scope,
    get_current_user,
    require_roles,
)
from app.services.communications_service import CommunicationsService
from app.services.customer_action_service import (
    CUSTOMER_ACTION_TTL,
    PROCESSING_ACTION_TTL,
    expire_customer_actions,
    extend_stale_action,
    pending_customer_actions,
    reconcile_stale_customer_actions,
    resume_dues_customer_action,
)
from app.services.dues_service import _dues_collect_response, run_dues_collect
from app.services.providers.factory import get_payment_provider
from app.services.transaction_finalizer import check_transaction

router = APIRouter(prefix="/transactions", tags=["transactions"])
logger = logging.getLogger(__name__)

_run_dues_collect = run_dues_collect


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------


@router.post("/", response_model=TransactionResponse, status_code=201)
def create_transaction(
    transaction_in: TransactionCreate,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(require_roles("admin", "finance_officer")),
):
    """Create a manual transaction record."""
    farmer = db.query(Farmer).filter(Farmer.id == transaction_in.farmer_id).first()
    if not farmer:
        raise HTTPException(status_code=404, detail="Farmer not found")
    enforce_cooperative_scope(current_user, farmer.cooperative_id)

    tx = Transaction(**transaction_in.model_dump())
    db.add(tx)
    db.commit()
    db.refresh(tx)
    return tx


@router.get("/", response_model=list[TransactionResponse])
async def list_transactions(
    farmer_id: int | None = None,
    status: TransactionStatus | None = None,
    transaction_type: TransactionType | None = None,
    cooperative_id: int | None = None,
    skip: int = 0,
    limit: int = 100,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_current_user),
    cooperative_scope: CooperativeScope | None = Depends(require_cooperative_scope),
):
    """List transactions with optional filters."""
    settings = get_settings()
    scoped_coop_id = resolve_cooperative_scope(
        current_user=current_user,
        cooperative_id=cooperative_id,
        settings=settings,
    )
    await reconcile_stale_customer_actions(
        db,
        cooperative_id=scoped_coop_id,
    )
    expire_customer_actions(db, cooperative_id=scoped_coop_id)
    query = db.query(Transaction).join(Farmer, Transaction.farmer_id == Farmer.id).filter(
        Farmer.cooperative_id == scoped_coop_id
    )
    if farmer_id is not None:
        query = query.filter(Transaction.farmer_id == farmer_id)
    if status is not None:
        query = query.filter(Transaction.status == status)
    if transaction_type is not None:
        query = query.filter(Transaction.transaction_type == transaction_type)
    return query.order_by(Transaction.created_at.desc()).offset(skip).limit(limit).all()


@router.get("/webhook-events", response_model=list[PaymentWebhookEventResponse])
def list_webhook_events(
    skip: int = 0,
    limit: int = 100,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_current_user),
):
    """Audit log of incoming Moolre payment webhooks."""
    settings = get_settings()
    if settings.auth_enabled:
        if current_user is None:
            raise HTTPException(status_code=401, detail="Authentication required")
    else:
        raise HTTPException(status_code=404, detail="Not found")
    query = db.query(PaymentWebhookEvent)
    if current_user is not None:
        query = (
            query.join(Transaction, PaymentWebhookEvent.transaction_id == Transaction.id)
            .join(Farmer, Transaction.farmer_id == Farmer.id)
            .filter(Farmer.cooperative_id == current_user.cooperative_id)
        )
    return (
        query
        .order_by(PaymentWebhookEvent.received_at.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )


@router.get("/farmer/{farmer_id}", response_model=list[TransactionResponse])
def get_farmer_transactions(
    farmer_id: int,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_current_user),
    cooperative_scope: CooperativeScope | None = Depends(require_cooperative_scope),
):
    """Get all transactions for a specific farmer."""
    farmer = db.query(Farmer).filter(Farmer.id == farmer_id).first()
    if not farmer:
        raise HTTPException(status_code=404, detail="Farmer not found")

    settings = get_settings()
    if settings.auth_enabled:
        if current_user is None:
            raise HTTPException(status_code=401, detail="Authentication required")
        enforce_cooperative_scope(current_user, farmer.cooperative_id)

    return (
        db.query(Transaction)
        .filter(Transaction.farmer_id == farmer_id)
        .order_by(Transaction.created_at.desc())
        .all()
    )


@router.get("/{transaction_id}", response_model=TransactionResponse)
def get_transaction(
    transaction_id: int,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_current_user),
    cooperative_scope: CooperativeScope | None = Depends(require_cooperative_scope),
):
    """Get a transaction by ID."""
    tx = db.query(Transaction).filter(Transaction.id == transaction_id).first()
    if not tx:
        raise HTTPException(status_code=404, detail="Transaction not found")
    farmer = db.query(Farmer).filter(Farmer.id == tx.farmer_id).first()
    if not farmer:
        raise HTTPException(status_code=404, detail="Transaction not found")
    enforce_cooperative_scope(current_user, farmer.cooperative_id)
    return tx


@router.get("/{transaction_id}/receipt")
def get_transaction_receipt(
    transaction_id: int,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_current_user),
    cooperative_scope: CooperativeScope | None = Depends(require_cooperative_scope),
):
    tx = db.query(Transaction).filter(Transaction.id == transaction_id).first()
    if not tx or not tx.farmer:
        raise HTTPException(status_code=404, detail="Transaction not found")
    enforce_cooperative_scope(current_user, tx.farmer.cooperative_id)
    webhook_events = (
        db.query(PaymentWebhookEvent)
        .filter(PaymentWebhookEvent.transaction_id == tx.id)
        .order_by(PaymentWebhookEvent.received_at)
        .all()
    )
    return {
        "receipt_number": f"AGO-TX-{tx.id:08d}",
        "transaction": TransactionResponse.model_validate(tx),
        "provider_events": [
            {
                "event_type": event.event_type,
                "signature_valid": event.signature_valid,
                "processed": event.processed,
                "message": event.message,
                "received_at": event.received_at,
            }
            for event in webhook_events
        ],
    }


@router.post("/{transaction_id}/reconcile")
async def reconcile_transaction(
    transaction_id: int,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(require_roles("admin", "finance_officer")),
):
    tx = db.query(Transaction).filter(Transaction.id == transaction_id).first()
    if not tx or not tx.farmer:
        raise HTTPException(status_code=404, detail="Transaction not found")
    enforce_cooperative_scope(current_user, tx.farmer.cooperative_id)
    if not tx.provider_payment_ref and not tx.provider_transfer_ref:
        raise HTTPException(status_code=409, detail="Transaction has no provider reference")

    cooperative_id = tx.farmer.cooperative_id
    previous_status = tx.status
    result = await check_transaction(db, transaction_id)
    if result.provider_status == "unavailable":
        raise HTTPException(
            status_code=502,
            detail="The payment provider could not be reached. Try again shortly.",
        )
    tx = result.transaction
    if current_user:
        db.add(
            AdminAuditLog(
                cooperative_id=cooperative_id,
                actor_id=str(current_user.id),
                action="payment.reconciled",
                resource_type="transaction",
                resource_id=str(tx.id),
                details=(
                    f"provider_status={result.provider_status};"
                    f"previous_status={previous_status.value};"
                    f"applied_status={tx.status.value};"
                    f"outcome={result.outcome}"
                ),
            )
        )
    db.commit()
    db.refresh(tx)
    return {
        "transaction": TransactionResponse.model_validate(tx),
        "provider_status": result.provider_status,
        "outcome": result.outcome,
        "needs_review": result.review,
        "reference": tx.provider_transfer_ref or tx.provider_payment_ref,
    }


@router.patch("/{transaction_id}/status", response_model=TransactionResponse)
def update_transaction_status(
    transaction_id: int,
    update: TransactionStatusUpdate,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(require_roles("admin", "finance_officer")),
):
    """Update non-payment transaction status (admin only; cannot force completed)."""
    settings = get_settings()
    if settings.auth_enabled and current_user is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    if settings.is_production:
        raise HTTPException(status_code=404, detail="Not found")

    if update.status == TransactionStatus.completed:
        raise HTTPException(
            status_code=403,
            detail="Cannot mark completed manually — use Moolre webhook confirmation",
        )

    tx = db.query(Transaction).filter(Transaction.id == transaction_id).first()
    if not tx:
        raise HTTPException(status_code=404, detail="Transaction not found")
    farmer = db.query(Farmer).filter(Farmer.id == tx.farmer_id).first()
    if not farmer:
        raise HTTPException(status_code=404, detail="Transaction not found")
    enforce_cooperative_scope(current_user, farmer.cooperative_id)
    tx.status = update.status
    db.commit()
    db.refresh(tx)
    return tx


# ---------------------------------------------------------------------------
# Dues collection via Moolre USSD push
# ---------------------------------------------------------------------------


@router.post("/dues/collect", response_model=DuesCollectResponse)
async def collect_dues(
    request: DuesCollectRequest,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(require_roles("admin", "finance_officer")),
):
    """
    Disabled for staff: farmers initiate dues payments through AgroOS USSD.
    """
    settings = get_settings()
    if current_user is not None or settings.app_env.lower() not in ("test", "testing"):
        raise HTTPException(
            status_code=403,
            detail="Dues payments must be initiated by the farmer through USSD.",
        )

    # Kept temporarily for migration history; unreachable by policy.
    expire_customer_actions(db, farmer_id=request.farmer_id)
    farmer = (
        db.query(Farmer)
        .filter(Farmer.id == request.farmer_id)
        .with_for_update()
        .first()
    )
    if not farmer:
        raise HTTPException(status_code=404, detail="Farmer not found")
    enforce_cooperative_scope(current_user, farmer.cooperative_id)

    existing = (
        db.query(Transaction)
        .filter(
            Transaction.farmer_id == farmer.id,
            Transaction.transaction_type == TransactionType.dues,
            Transaction.status == TransactionStatus.pending,
            Transaction.initiation_channel == "dashboard",
            Transaction.customer_action.in_(
                ("none", "initiating", "otp", "processing_otp", "approval")
            ),
        )
        .order_by(Transaction.created_at.desc())
        .first()
    )
    if existing:
        if abs(float(existing.amount) - float(request.amount)) >= 0.01:
            raise HTTPException(
                status_code=409,
                detail="This member already has a pending dues request.",
            )
        if existing.customer_action == "none":
            # Retire transactions created by the pre-initiating-state version.
            existing.status = TransactionStatus.failed
            db.commit()
            existing = None
        elif existing.customer_action in ("initiating", "processing_otp"):
            if (
                existing.action_expires_at
                and existing.action_expires_at <= datetime.utcnow()
            ):
                check = await check_transaction(db, existing.id)
                if check.provider_status == "unavailable":
                    raise HTTPException(
                        status_code=503,
                        detail=(
                            "The existing payment request could not be reconciled. "
                            "Try again shortly."
                        ),
                    )
                existing = check.transaction
                if existing.status == TransactionStatus.failed:
                    existing = None
                elif existing.status == TransactionStatus.pending:
                    extend_stale_action(db, existing.id)
                    db.refresh(existing)
            if existing is not None:
                return _dues_collect_response(
                    existing,
                    {
                        "outcome": (
                            "completed"
                            if existing.status == TransactionStatus.completed
                            else existing.customer_action
                        ),
                        "message": (
                            "Payment completed."
                            if existing.status == TransactionStatus.completed
                            else "The existing payment request is still being reconciled."
                        ),
                    },
                )
        if existing is not None:
            outcome = (
                "verification_required"
                if existing.customer_action == "otp"
                else (
                    "processing_otp"
                    if existing.customer_action == "processing_otp"
                    else "push_sent"
                )
            )
            return _dues_collect_response(
                existing,
                {
                    "outcome": outcome,
                    "verification_required": existing.customer_action == "otp",
                    "message": "The existing payment request is still awaiting the member.",
                },
            )

    ext_ref = str(uuid.uuid4())
    result = await _run_dues_collect(
        farmer=farmer,
        amount=request.amount,
        channel=request.channel,
        description=request.description,
        external_ref=ext_ref,
        otp_code=None,
        db=db,
        initiation_channel="dashboard",
    )
    if result.customer_action == "otp":
        try:
            await CommunicationsService().send_payment_action_required(
                farmer=farmer,
                amount=request.amount,
                reference=result.provider_payment_ref or ext_ref,
                db=db,
                sent_by=str(current_user.id) if current_user else None,
            )
        except Exception as exc:
            # The pending action remains visible in USSD even if SMS delivery
            # fails; Moolre already sends the OTP to the payer phone.
            logger.warning(
                "Could not send payment-action SMS for transaction %s: %s",
                result.transaction_id,
                exc,
            )
    return result


@router.post("/payment-link", response_model=PaymentLinkResponse)
async def create_payment_link(
    request: PaymentLinkRequest,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(require_roles("admin", "finance_officer")),
):
    """Disabled for staff: farmers initiate payments through AgroOS USSD."""
    settings = get_settings()
    if current_user is not None or settings.app_env.lower() not in ("test", "testing"):
        raise HTTPException(
            status_code=403,
            detail="Payments must be initiated by the farmer through USSD.",
        )

    # Kept temporarily for migration history; unreachable by policy.
    farmer = db.query(Farmer).filter(Farmer.id == request.farmer_id).first()
    if not farmer:
        raise HTTPException(status_code=404, detail="Farmer not found")
    enforce_cooperative_scope(current_user, farmer.cooperative_id)

    ext_ref = str(uuid.uuid4())
    tx = Transaction(
        farmer_id=farmer.id,
        transaction_type=TransactionType.dues,
        amount=request.amount,
        currency=request.currency,
        status=TransactionStatus.pending,
        provider_payment_ref=ext_ref,
        payer_phone=farmer.phone,
        description=request.description,
    )
    db.add(tx)
    db.commit()
    db.refresh(tx)

    provider = get_payment_provider()
    try:
        result = await provider.generate_payment_link(
            amount=request.amount,
            email=request.email,
            currency=request.currency,
            external_ref=ext_ref,
            metadata={"farmer_id": farmer.id, "transaction_id": tx.id},
        )
    except Exception:
        tx.status = TransactionStatus.failed
        db.commit()
        raise

    if not result.get("success"):
        tx.status = TransactionStatus.failed
        db.commit()

    return PaymentLinkResponse(
        success=result.get("success", False),
        payment_url=result.get("payment_url"),
        reference=result.get("reference", ext_ref),
        transaction_id=tx.id,
    )


# ---------------------------------------------------------------------------
# Provider wallet sync — list transactions / balance from the payment provider
#
# Canonical paths are provider-neutral (/transactions/provider/*). The
# /transactions/moolre/* aliases are kept for existing clients and hidden from
# the OpenAPI schema.
# ---------------------------------------------------------------------------


@router.get("/provider/account-transactions", name="provider_account_transactions")
@router.get(
    "/moolre/account-transactions",
    name="provider_account_transactions_legacy",
    include_in_schema=False,
)
async def list_provider_transactions(
    start_date: str | None = None,
    end_date: str | None = None,
    limit: int = 50,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(require_roles("admin", "finance_officer")),
):
    """
    Proxy to the payment provider's list-transactions API for the cooperative wallet.
    Returns the provider's transaction data for the finance dashboard.
    """
    provider = get_payment_provider()
    cooperative_account = None
    if current_user and current_user.cooperative_id:
        cooperative = db.query(Cooperative).filter(
            Cooperative.id == current_user.cooperative_id
        ).first()
        cooperative_account = (
            cooperative.wallet_account_id if cooperative else None
        )
        if not cooperative_account:
            raise HTTPException(
                status_code=409,
                detail="Cooperative wallet is not provisioned",
            )
    return await provider.list_transactions(
        account_number=provider.resolve_account_number(cooperative_account),
        start_date=start_date,
        end_date=end_date,
        limit=limit,
    )


@router.get("/provider/wallet-balance", name="provider_wallet_balance")
@router.get(
    "/moolre/wallet-balance",
    name="provider_wallet_balance_legacy",
    include_in_schema=False,
)
async def get_wallet_balance(
    db: Session = Depends(get_db),
    current_user: User | None = Depends(require_roles("admin", "finance_officer")),
):
    """Check the cooperative's wallet balance at the payment provider."""
    provider = get_payment_provider()
    cooperative_account = None
    if current_user and current_user.cooperative_id:
        cooperative = db.query(Cooperative).filter(
            Cooperative.id == current_user.cooperative_id
        ).first()
        cooperative_account = (
            cooperative.wallet_account_id if cooperative else None
        )
        if not cooperative_account:
            raise HTTPException(
                status_code=409,
                detail="Cooperative wallet is not provisioned",
            )
    return await provider.account_status(
        account_number=provider.resolve_account_number(cooperative_account)
    )
