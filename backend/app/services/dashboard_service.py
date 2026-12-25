"""Cooperative-wide figures and pages for the administrator dashboard.

Totals are computed by the database over every record in the cooperative, so
they stay correct however many rows the browser has loaded. Pages always end
their ordering with the primary key: rows that share a name or timestamp must
not move between pages.
"""

from datetime import datetime, timedelta

from sqlalchemy import and_, case, func, or_
from sqlalchemy.orm import Query, Session, joinedload, selectinload

from app.constants import CREDIT_ELIGIBLE_SCORE
from app.models.models import (
    CooperativeMembership,
    Farmer,
    Loan,
    LoanStatus,
    MembershipStatus,
    Production,
    Transaction,
    TransactionStatus,
    TransactionType,
)

# Money members pay in. Loan disbursements and payouts go the other way and
# must not count as collected.
INBOUND_TYPES = (TransactionType.dues, TransactionType.repayment)
USSD_INITIATION_CHANNELS = ("ussdk", "moolre_ussd")
USSD_CHANNEL_CODES = ("13", "6", "7")

TOP_MEMBERS = 4
REVIEW_MEMBERS = 3
RECENT_TRANSACTIONS = 5


def _count_if(condition):
    return func.coalesce(func.sum(case((condition, 1), else_=0)), 0)


def _sum_if(condition, amount):
    return func.coalesce(func.sum(case((condition, amount), else_=0)), 0)


def _owned_by(query: Query, column, cooperative_id: int) -> Query:
    return query.join(
        CooperativeMembership, column == CooperativeMembership.id
    ).filter(CooperativeMembership.cooperative_id == cooperative_id)


def _member_rows(db: Session, cooperative_id: int) -> Query:
    return (
        db.query(CooperativeMembership)
        .options(joinedload(CooperativeMembership.farmer))
        .join(Farmer, CooperativeMembership.farmer_id == Farmer.id)
        .filter(CooperativeMembership.cooperative_id == cooperative_id)
    )


def _with_member_name(model):
    return joinedload(model.farmer).joinedload(CooperativeMembership.farmer)


def member_totals(db: Session, cooperative_id: int) -> dict:
    score = func.coalesce(CooperativeMembership.trust_score, 0)
    is_active = CooperativeMembership.membership_status == MembershipStatus.active
    row = (
        db.query(
            func.count(CooperativeMembership.id),
            _count_if(is_active),
            _count_if(
                CooperativeMembership.created_at
                > datetime.utcnow() - timedelta(days=30)
            ),
            _count_if(score >= CREDIT_ELIGIBLE_SCORE),
            _count_if(score < CREDIT_ELIGIBLE_SCORE),
            func.avg(score),
            _count_if(and_(is_active, CooperativeMembership.sms_consent.is_(True))),
        )
        .filter(CooperativeMembership.cooperative_id == cooperative_id)
        .one()
    )
    return {
        "total": row[0],
        "active": row[1],
        "joined_recently": row[2],
        "credit_eligible": row[3],
        "needs_review": row[4],
        "average_trust_score": None if row[5] is None else round(float(row[5]), 1),
        "sms_reachable": row[6],
    }


def dues_totals(db: Session, cooperative_id: int) -> dict:
    query = db.query(
        func.coalesce(func.sum(Transaction.amount), 0), func.count(Transaction.id)
    )
    amount, count = (
        _owned_by(query, Transaction.farmer_id, cooperative_id)
        .filter(
            Transaction.transaction_type == TransactionType.dues,
            Transaction.status == TransactionStatus.completed,
        )
        .one()
    )
    return {"collected_amount": float(amount), "completed_count": count}


def ranked_members(db: Session, cooperative_id: int) -> tuple[list, list]:
    """Return the best credit scores and the members most in need of review."""
    score = func.coalesce(CooperativeMembership.trust_score, 0)
    members = _member_rows(db, cooperative_id)
    top = (
        members.filter(score >= CREDIT_ELIGIBLE_SCORE)
        .order_by(score.desc(), Farmer.name, CooperativeMembership.id)
        .limit(TOP_MEMBERS)
        .all()
    )
    review = (
        members.filter(score < CREDIT_ELIGIBLE_SCORE)
        .order_by(score, Farmer.name, CooperativeMembership.id)
        .limit(REVIEW_MEMBERS)
        .all()
    )
    return top, review


def transactions_query(db: Session, cooperative_id: int) -> Query:
    return _owned_by(db.query(Transaction), Transaction.farmer_id, cooperative_id)


def newest_transactions(query: Query, *, skip: int, limit: int) -> list[Transaction]:
    return (
        query.options(_with_member_name(Transaction))
        .order_by(Transaction.created_at.desc(), Transaction.id.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )


def payment_stats(db: Session, cooperative_id: int) -> dict:
    # Mirrors the "Method" label in the payments table.
    is_ussd = or_(
        Transaction.initiation_channel.in_(USSD_INITIATION_CHANNELS),
        func.coalesce(Transaction.channel, "").in_(USSD_CHANNEL_CODES),
    )
    has_channel = func.coalesce(Transaction.channel, "") != ""
    query = db.query(
        func.coalesce(func.sum(Transaction.amount), 0),
        func.count(Transaction.id),
        _sum_if(is_ussd, Transaction.amount),
        _sum_if(and_(~is_ussd, has_channel), Transaction.amount),
    )
    row = (
        _owned_by(query, Transaction.farmer_id, cooperative_id)
        .filter(
            Transaction.status == TransactionStatus.completed,
            Transaction.transaction_type.in_(INBOUND_TYPES),
        )
        .one()
    )
    return {
        "collected_amount": float(row[0]),
        "completed_count": row[1],
        "ussd_amount": float(row[2]),
        "other_channel_amount": float(row[3]),
    }


def members_page(
    db: Session, cooperative_id: int, *, skip: int, limit: int
) -> tuple[list, int]:
    query = _member_rows(db, cooperative_id)
    rows = (
        query.order_by(Farmer.name, CooperativeMembership.id)
        .offset(skip)
        .limit(limit)
        .all()
    )
    return rows, query.count()


def loans_page(
    db: Session, cooperative_id: int, *, skip: int, limit: int
) -> tuple[list, int]:
    query = _owned_by(db.query(Loan), Loan.farmer_id, cooperative_id)
    rows = (
        query.options(_with_member_name(Loan), selectinload(Loan.reminders))
        .order_by(Loan.created_at.desc(), Loan.id.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )
    return rows, query.count()


def loan_stats(db: Session, cooperative_id: int) -> dict:
    disbursed = Loan.status == LoanStatus.disbursed
    requested = Loan.status == LoanStatus.requested
    query = db.query(
        _count_if(disbursed),
        _sum_if(disbursed, Loan.amount),
        _count_if(requested),
        _sum_if(requested, Loan.amount),
    )
    row = _owned_by(query, Loan.farmer_id, cooperative_id).one()
    return {
        "disbursed_count": row[0],
        "disbursed_amount": float(row[1]),
        "requested_count": row[2],
        "requested_amount": float(row[3]),
    }


def productions_page(
    db: Session, cooperative_id: int, *, skip: int, limit: int
) -> tuple[list, int]:
    query = _owned_by(db.query(Production), Production.farmer_id, cooperative_id)
    rows = (
        query.options(_with_member_name(Production))
        .order_by(Production.created_at.desc(), Production.id.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )
    return rows, query.count()


def production_stats(db: Session, cooperative_id: int) -> dict:
    # Records from before crop and animal logs were unified only fill the
    # legacy crop columns.
    actual = func.coalesce(Production.quantity, Production.quantity_kg)
    expected = func.coalesce(Production.expected_quantity, Production.expected_kg)
    product = func.coalesce(
        func.nullif(Production.product_name, ""), Production.crop_type
    )
    by_unit = (
        _owned_by(
            db.query(Production.unit, func.sum(actual), func.sum(expected)),
            Production.farmer_id,
            cooperative_id,
        )
        .group_by(Production.unit)
        .all()
    )
    records = func.count(Production.id)
    top = (
        _owned_by(
            db.query(product.label("product_label"), records),
            Production.farmer_id,
            cooperative_id,
        )
        .filter(product.is_not(None), product != "")
        .group_by("product_label")
        .order_by(records.desc(), "product_label")
        .first()
    )
    return {
        "actual_by_unit": {
            unit: float(total) for unit, total, _ in by_unit if total is not None
        },
        "expected_by_unit": {
            unit: float(total) for unit, _, total in by_unit if total is not None
        },
        "top_product": top[0] if top else None,
        "top_product_count": top[1] if top else 0,
    }
