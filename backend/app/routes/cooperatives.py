"""Cooperative Management Routes"""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.config import get_settings
from app.constants import MAX_PAGE_SIZE
from app.database.db import get_db
from app.models.models import AdminAuditLog, Cooperative, User
from app.schemas.schemas import (
    CooperativeCreate,
    CooperativeResponse,
    CooperativeUpdate,
)
from app.dependencies.cooperative_scope import CooperativeScope, require_cooperative_scope
from app.services.auth_service import (
    enforce_cooperative_scope,
    get_current_user,
    require_roles,
)
from app.services import entitlements
from app.services import subscription_lifecycle as lifecycle
from app.services.providers.factory import get_payment_provider
from app.services.ussd_codes import assign_ussd_code

router = APIRouter(prefix="/cooperatives", tags=["cooperatives"])


@router.post("/", response_model=CooperativeResponse, status_code=201)
def create_cooperative(
    cooperative: CooperativeCreate,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(require_roles("admin")),
):
    """Create a new farmer cooperative."""
    if current_user is not None:
        raise HTTPException(status_code=403, detail="Create cooperatives through signup")
    db_coop = Cooperative(**cooperative.model_dump())
    db.add(db_coop)
    assign_ussd_code(db, db_coop)
    db.commit()
    db.refresh(db_coop)
    return db_coop


@router.get("/", response_model=list[CooperativeResponse])
def list_cooperatives(
    skip: int = 0,
    limit: int = Query(default=100, le=MAX_PAGE_SIZE),
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_current_user),
    cooperative_scope: CooperativeScope | None = Depends(require_cooperative_scope),
):
    """List all cooperatives."""
    query = db.query(Cooperative)
    if current_user is not None:
        query = query.filter(Cooperative.id == current_user.cooperative_id)
    return query.offset(skip).limit(limit).all()


@router.get("/{cooperative_id}", response_model=CooperativeResponse)
def get_cooperative(
    cooperative_id: int,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_current_user),
    cooperative_scope: CooperativeScope | None = Depends(require_cooperative_scope),
):
    """Get a cooperative by ID."""
    enforce_cooperative_scope(current_user, cooperative_id)
    coop = db.query(Cooperative).filter(Cooperative.id == cooperative_id).first()
    if not coop:
        raise HTTPException(status_code=404, detail="Cooperative not found")
    return coop


@router.get("/{cooperative_id}/usage")
def get_cooperative_usage(
    cooperative_id: int,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_current_user),
    cooperative_scope: CooperativeScope | None = Depends(require_cooperative_scope),
) -> dict:
    """Usage vs plan limits (members, workers, SMS) and feature availability.

    Computed on the *effective* plan after applying lifecycle transitions, so
    the dashboard shows exactly what the API will enforce.
    """
    enforce_cooperative_scope(current_user, cooperative_id)
    coop = db.query(Cooperative).filter(Cooperative.id == cooperative_id).first()
    if not coop:
        raise HTTPException(status_code=404, detail="Cooperative not found")
    return entitlements.usage_summary(db, coop)


@router.put("/{cooperative_id}", response_model=CooperativeResponse)
def update_cooperative(
    cooperative_id: int,
    updates: CooperativeUpdate,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(require_roles("admin")),
):
    """Update a cooperative (partial update)."""
    enforce_cooperative_scope(current_user, cooperative_id)
    coop = db.query(Cooperative).filter(Cooperative.id == cooperative_id).first()
    if not coop:
        raise HTTPException(status_code=404, detail="Cooperative not found")

    update_values = updates.model_dump(exclude_none=True)
    if {"subscription_status", "subscription_expires_at"} & updates.model_fields_set:
        raise HTTPException(
            status_code=403,
            detail="Subscription lifecycle fields are managed by billing",
        )
    if "subscription_plan" in updates.model_fields_set:
        requested_plan = update_values.get("subscription_plan")
        if not (coop.subscription_plan == "growth" and requested_plan == "starter"):
            raise HTTPException(
                status_code=403,
                detail="Plan upgrades require a completed checkout",
            )
        # Downgrade is immediate: free tier has no billing period.
        update_values["subscription_status"] = lifecycle.STATUS_ACTIVE
        update_values["subscription_expires_at"] = None
        update_values["subscription_band"] = None

    # Money is collected into this account, so it only ever comes from provisioning.
    requested_wallet = update_values.pop("wallet_account_id", None)
    if (requested_wallet or None) not in (None, coop.wallet_account_id):
        raise HTTPException(
            status_code=403,
            detail="The wallet account is set by wallet provisioning and cannot be edited",
        )

    for field, value in update_values.items():
        setattr(coop, field, value)

    if current_user:
        db.add(
            AdminAuditLog(
                cooperative_id=coop.id,
                actor_id=str(current_user.id),
                action="settings.updated",
                resource_type="cooperative",
                resource_id=str(coop.id),
                details="fields=" + ",".join(sorted(update_values)),
            )
        )
    db.commit()
    db.refresh(coop)
    return coop


@router.post("/{cooperative_id}/wallet/provision", response_model=CooperativeResponse)
async def provision_wallet(
    cooperative_id: int,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(require_roles("admin")),
):
    """Provision a Moolre sub-wallet for the cooperative."""
    enforce_cooperative_scope(current_user, cooperative_id)
    coop = db.query(Cooperative).filter(Cooperative.id == cooperative_id).first()
    if not coop:
        raise HTTPException(status_code=404, detail="Cooperative not found")
        
    if coop.wallet_account_id:
        raise HTTPException(status_code=400, detail="Wallet already provisioned")
        
    provider = get_payment_provider()
    result = await provider.create_account(
        account_name=coop.name,
        currency=coop.currency or "GHS",
    )
    
    if not result.get("success"):
        raise HTTPException(
            status_code=400, 
            detail=f"Failed to provision wallet: {result.get('raw', {}).get('message', 'Unknown error')}"
        )
        
    coop.wallet_account_id = result.get("account_number")
    
    if current_user:
        db.add(
            AdminAuditLog(
                cooperative_id=coop.id,
                actor_id=str(current_user.id),
                action="wallet.provisioned",
                resource_type="cooperative",
                resource_id=str(coop.id),
                details=f"account_number={coop.wallet_account_id}",
            )
        )
    db.commit()
    db.refresh(coop)
    return coop


@router.delete("/{cooperative_id}", status_code=204)
def delete_cooperative(
    cooperative_id: int,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(require_roles("admin")),
):
    """Delete a cooperative (only if it has no farmers)."""
    if get_settings().is_production:
        raise HTTPException(status_code=404, detail="Not found")
    enforce_cooperative_scope(current_user, cooperative_id)
    coop = db.query(Cooperative).filter(Cooperative.id == cooperative_id).first()
    if not coop:
        raise HTTPException(status_code=404, detail="Cooperative not found")
    if coop.memberships:
        raise HTTPException(
            status_code=409,
            detail="Cannot delete a cooperative with active farmers. Remove members first.",
        )
    db.delete(coop)
    db.commit()
