"""Read endpoints behind the administrator dashboard.

Every list reports the cooperative-wide ``total`` so the client can load the
remaining pages, or say that it is only showing part of the history.
"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.config import get_settings
from app.constants import DASHBOARD_PAGE_SIZE
from app.database.db import get_db
from app.dependencies.cooperative_scope import resolve_cooperative_scope
from app.models.models import User
from app.schemas.dashboard import (
    DashboardLoan,
    DashboardProduction,
    DashboardSummary,
    DashboardTransaction,
    LoanPage,
    MemberPage,
    ProductionPage,
    TransactionPage,
)
from app.services import dashboard_service
from app.services.auth_service import get_current_user, require_roles
from app.services.customer_action_service import (
    expire_customer_actions,
    reconcile_stale_customer_actions,
)
from app.services.entitlements import require_feature

router = APIRouter(prefix="/dashboard", tags=["dashboard"])

Skip = Query(default=0, ge=0)
Limit = Query(default=100, ge=1, le=DASHBOARD_PAGE_SIZE)


def _scope(user: User | None, cooperative_id: int | None) -> int:
    return resolve_cooperative_scope(
        current_user=user,
        cooperative_id=cooperative_id,
        settings=get_settings(),
    )


def _named(schema, records) -> list:
    return [
        schema.model_validate(record).model_copy(
            update={"member_name": record.farmer.name}
        )
        for record in records
    ]


@router.get("/summary", response_model=DashboardSummary)
def get_summary(
    cooperative_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_current_user),
):
    """Headline figures for the overview, which every staff role may open."""
    scope = _scope(current_user, cooperative_id)
    top, review = dashboard_service.ranked_members(db, scope)
    recent = dashboard_service.newest_transactions(
        dashboard_service.transactions_query(db, scope),
        skip=0,
        limit=dashboard_service.RECENT_TRANSACTIONS,
    )
    return {
        "members": dashboard_service.member_totals(db, scope),
        "dues": dashboard_service.dues_totals(db, scope),
        "top_members": top,
        "review_members": review,
        "recent_transactions": _named(DashboardTransaction, recent),
    }


@router.get("/members", response_model=MemberPage)
def list_members(
    cooperative_id: int | None = None,
    skip: int = Skip,
    limit: int = Limit,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_current_user),
):
    """Members in name order."""
    items, total = dashboard_service.members_page(
        db, _scope(current_user, cooperative_id), skip=skip, limit=limit
    )
    return {"items": items, "total": total}


@router.get("/transactions", response_model=TransactionPage)
async def list_transactions(
    cooperative_id: int | None = None,
    skip: int = Skip,
    limit: int = Limit,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(require_roles("admin", "finance_officer")),
):
    """Payments, newest first, with whole-cooperative totals on the first page."""
    scope = _scope(current_user, cooperative_id)
    if skip == 0:
        # Same recovery step as GET /transactions/, once per load rather than
        # once per page because it may call the payment provider.
        await reconcile_stale_customer_actions(db, cooperative_id=scope)
        expire_customer_actions(db, cooperative_id=scope)
    query = dashboard_service.transactions_query(db, scope)
    items = dashboard_service.newest_transactions(query, skip=skip, limit=limit)
    return {
        "items": _named(DashboardTransaction, items),
        "total": query.count(),
        "stats": dashboard_service.payment_stats(db, scope) if skip == 0 else None,
    }


@router.get(
    "/loans",
    response_model=LoanPage,
    dependencies=[Depends(require_feature("loans"))],
)
def list_loans(
    cooperative_id: int | None = None,
    skip: int = Skip,
    limit: int = Limit,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(require_roles("admin", "finance_officer")),
):
    """Loans, newest first, with whole-cooperative totals on the first page."""
    scope = _scope(current_user, cooperative_id)
    items, total = dashboard_service.loans_page(db, scope, skip=skip, limit=limit)
    return {
        "items": _named(DashboardLoan, items),
        "total": total,
        "stats": dashboard_service.loan_stats(db, scope) if skip == 0 else None,
    }


@router.get("/productions", response_model=ProductionPage)
def list_productions(
    cooperative_id: int | None = None,
    skip: int = Skip,
    limit: int = Limit,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_current_user),
):
    """Production logs, newest first, with whole-cooperative totals on page one."""
    scope = _scope(current_user, cooperative_id)
    items, total = dashboard_service.productions_page(
        db, scope, skip=skip, limit=limit
    )
    return {
        "items": _named(DashboardProduction, items),
        "total": total,
        "stats": dashboard_service.production_stats(db, scope) if skip == 0 else None,
    }
