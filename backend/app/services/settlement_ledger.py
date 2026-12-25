"""Settlement line completion and rollups, shared by every payout entry point.

Nothing here commits: callers hold the settlement lock and commit once.
"""

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy.orm import Session

from app.models.models import (
    AdminAuditLog,
    DisbursementBatch,
    DisbursementBatchStatus,
    Loan,
    LoanStatus,
    ProduceSale,
    ProduceSaleStatus,
    SettlementDeduction,
    SettlementDeductionType,
    SettlementLine,
    SettlementLineStatus,
    SettlementRun,
    SettlementStatus,
    Transaction,
    TransactionStatus,
)

CENT = Decimal("0.01")


def money(value: Decimal | int | str) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def lock_settlement(db: Session, settlement_id: int) -> SettlementRun:
    return (
        db.query(SettlementRun)
        .filter(SettlementRun.id == settlement_id)
        .populate_existing()
        .with_for_update()
        .one()
    )


def loan_deductions(db: Session, line_ids: list[int]) -> list[SettlementDeduction]:
    return (
        db.query(SettlementDeduction)
        .filter(
            SettlementDeduction.settlement_line_id.in_(line_ids),
            SettlementDeduction.deduction_type == SettlementDeductionType.loan,
            SettlementDeduction.loan_id.is_not(None),
        )
        .order_by(SettlementDeduction.loan_id)
        .all()
    )


def loan_payout_in_flight(
    db: Session, loan_id: int, *, excluding_line_id: int | None = None
) -> int | None:
    """Return the settlement now sending a payout that deducted this loan."""
    query = (
        db.query(SettlementLine.settlement_run_id)
        .join(
            SettlementDeduction,
            SettlementDeduction.settlement_line_id == SettlementLine.id,
        )
        .filter(
            SettlementDeduction.loan_id == loan_id,
            SettlementLine.status == SettlementLineStatus.processing,
        )
    )
    if excluding_line_id is not None:
        query = query.filter(SettlementLine.id != excluding_line_id)
    return query.limit(1).scalar()


def complete_line(db: Session, settlement: SettlementRun, line: SettlementLine) -> None:
    """Mark a line paid and repay the loans it deducted, each at most once."""
    line.status = SettlementLineStatus.paid
    line.paid_at = datetime.utcnow()
    line.last_error = None
    for deduction in loan_deductions(db, [line.id]):
        loan = (
            db.query(Loan)
            .filter(Loan.id == deduction.loan_id)
            .populate_existing()
            .with_for_update()
            .one()
        )
        if loan.status == LoanStatus.disbursed and money(deduction.amount) == money(
            loan.amount
        ):
            loan.status = LoanStatus.repaid
            loan.repaid_at = datetime.utcnow()
            continue
        # The money was withheld but the loan did not need it. Staff must
        # return it, so leave a record they can find.
        db.add(
            AdminAuditLog(
                cooperative_id=settlement.cooperative_id,
                actor_id="system",
                action="payment.needs_review",
                resource_type="settlement_line",
                resource_id=str(line.id),
                details=(
                    f"GHS {money(deduction.amount)} was deducted for loan "
                    f"#{loan.id}, which is {loan.status.value} at GHS "
                    f"{money(loan.amount)}. The member may be owed a refund."
                ),
            )
        )
    db.flush()


def unfinished_zero_lines(db: Session, settlement_id: int) -> list[SettlementLine]:
    """Lines with nothing to transfer whose loan repayments are not recorded.

    ``paid_at`` is what marks a line finished: older settlements stored these
    lines as ``paid`` without repaying their loans.
    """
    return (
        db.query(SettlementLine)
        .filter(
            SettlementLine.settlement_run_id == settlement_id,
            SettlementLine.net_amount == 0,
            SettlementLine.paid_at.is_(None),
        )
        .order_by(SettlementLine.id)
        .with_for_update()
        .all()
    )


def finish_zero_lines(db: Session, settlement: SettlementRun) -> list[SettlementLine]:
    """Complete lines fully consumed by deductions. There is nothing to send."""
    lines = unfinished_zero_lines(db, settlement.id)
    for line in lines:
        complete_line(db, settlement, line)
    return lines


def refresh_rollups(
    db: Session, settlement: SettlementRun, batch_id: int | None = None
) -> None:
    """Derive settlement, sale and batch status from the lines and transfers.

    A settlement sent back for approval keeps its status unless a late payout
    turns out to have paid its last line.
    """
    db.flush()
    disbursing = settlement.status in (
        SettlementStatus.processing,
        SettlementStatus.partially_paid,
        SettlementStatus.completed,
    )
    if disbursing:
        finish_zero_lines(db, settlement)
    statuses = {
        status
        for (status,) in db.query(SettlementLine.status).filter(
            SettlementLine.settlement_run_id == settlement.id
        )
    }
    if statuses == {SettlementLineStatus.paid}:
        settlement.status = SettlementStatus.completed
        settlement.completed_at = settlement.completed_at or datetime.utcnow()
        sale = (
            db.query(ProduceSale)
            .filter(ProduceSale.id == settlement.sale_id)
            .with_for_update()
            .one()
        )
        sale.status = ProduceSaleStatus.settled
    elif disbursing and SettlementLineStatus.failed in statuses:
        settlement.status = SettlementStatus.partially_paid
    elif disbursing:
        settlement.status = SettlementStatus.processing

    if batch_id is not None:
        batch = (
            db.query(DisbursementBatch)
            .filter(DisbursementBatch.id == batch_id)
            .with_for_update()
            .one()
        )
        tx_statuses = {
            status
            for (status,) in db.query(Transaction.status).filter(
                Transaction.disbursement_batch_id == batch_id
            )
        }
        # A batch without transfers settled only zero-amount lines.
        if tx_statuses <= {TransactionStatus.completed}:
            batch.status = DisbursementBatchStatus.completed
            batch.completed_at = batch.completed_at or datetime.utcnow()
        elif TransactionStatus.failed in tx_statuses:
            batch.status = DisbursementBatchStatus.partially_failed
            batch.completed_at = batch.completed_at or datetime.utcnow()
        else:
            batch.status = DisbursementBatchStatus.processing
    db.flush()
