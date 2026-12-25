"""Exact, auditable farmer settlement calculation and payout orchestration."""

import json
import logging
from datetime import datetime
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.models.models import (
    AdminAuditLog,
    BuyerPaymentReceipt,
    DisbursementBatch,
    DisbursementBatchStatus,
    Loan,
    LoanStatus,
    ProduceIntake,
    ProduceSale,
    ProduceSaleStatus,
    ReceiptStatus,
    SettlementDeduction,
    SettlementDeductionType,
    SettlementLine,
    SettlementLineStatus,
    SettlementRun,
    SettlementStatus,
    Transaction,
    TransactionStatus,
    TransactionType,
)
from app.schemas.market import SettlementCalculate
from app.services.loan_ledger import unused_payout_reference
from app.services.providers.factory import get_payment_provider
from app.services.settlement_ledger import (
    CENT,
    finish_zero_lines,
    loan_deductions,
    loan_payout_in_flight,
    lock_settlement,
    money,
    refresh_rollups,
    unfinished_zero_lines,
)
from app.services.transaction_finalizer import (
    check_transaction,
    finalize_transaction,
    refresh_trust_score,
    send_payout,
)

logger = logging.getLogger(__name__)

KG = Decimal("0.001")


def _allocate(total: Decimal, weights: list[Decimal]) -> list[Decimal]:
    """Allocate money exactly, assigning rounding residue to the last weight."""
    total = money(total)
    weight_total = sum(weights, Decimal("0"))
    if not weights:
        return []
    if total == 0 or weight_total == 0:
        return [Decimal("0.00") for _ in weights]
    allocated: list[Decimal] = []
    remaining = total
    for index, weight in enumerate(weights):
        if index == len(weights) - 1:
            share = remaining
        else:
            share = (total * weight / weight_total).quantize(
                CENT, rounding=ROUND_DOWN
            )
            remaining -= share
        allocated.append(money(share))
    return allocated


def _actor_id(user) -> str:
    return str(user.id) if user is not None else "system"


def _audit(
    db: Session,
    *,
    cooperative_id: int,
    actor_id: str,
    action: str,
    resource_type: str,
    resource_id: int,
    details: str | None = None,
) -> None:
    db.add(
        AdminAuditLog(
            cooperative_id=cooperative_id,
            actor_id=actor_id,
            action=action,
            resource_type=resource_type,
            resource_id=str(resource_id),
            details=details,
        )
    )


class SettlementService:
    @staticmethod
    def load(db: Session, settlement_id: int, cooperative_id: int) -> SettlementRun:
        settlement = (
            db.query(SettlementRun)
            .options(
                joinedload(SettlementRun.lines).joinedload(
                    SettlementLine.deductions
                )
            )
            .filter(
                SettlementRun.id == settlement_id,
                SettlementRun.cooperative_id == cooperative_id,
            )
            .first()
        )
        if not settlement:
            raise HTTPException(status_code=404, detail="Settlement not found")
        return settlement

    @staticmethod
    def calculate(
        db: Session,
        *,
        sale_id: int,
        cooperative_id: int,
        config: SettlementCalculate,
        actor,
    ) -> SettlementRun:
        sale = (
            db.query(ProduceSale)
            .filter(
                ProduceSale.id == sale_id,
                ProduceSale.cooperative_id == cooperative_id,
            )
            .with_for_update()
            .first()
        )
        if not sale:
            raise HTTPException(status_code=404, detail="Sale not found")
        if sale.status not in (
            ProduceSaleStatus.confirmed,
            ProduceSaleStatus.funded,
        ):
            raise HTTPException(
                status_code=409,
                detail="Only a confirmed sale can be settled",
            )
        if (
            db.query(SettlementRun)
            .filter(
                SettlementRun.sale_id == sale.id,
                SettlementRun.status != SettlementStatus.completed,
            )
            .first()
        ):
            raise HTTPException(
                status_code=409,
                detail="An active settlement already exists for this sale",
            )

        verified = money(
            db.query(func.coalesce(func.sum(BuyerPaymentReceipt.amount), 0))
            .filter(
                BuyerPaymentReceipt.sale_id == sale.id,
                BuyerPaymentReceipt.status == ReceiptStatus.verified,
            )
            .scalar()
        )
        gross_total = money(sale.gross_amount)
        if verified < gross_total:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Verified buyer funds are insufficient: "
                    f"GHS {verified:.2f} verified of GHS {gross_total:.2f}"
                ),
            )

        intakes = (
            db.query(ProduceIntake)
            .filter(
                ProduceIntake.aggregation_batch_id == sale.aggregation_batch_id,
                ProduceIntake.cooperative_id == cooperative_id,
            )
            .order_by(ProduceIntake.id)
            .with_for_update()
            .all()
        )
        if not intakes:
            raise HTTPException(status_code=409, detail="Sale batch has no intakes")

        by_member: dict[int, Decimal] = {}
        for intake in intakes:
            quantity = Decimal(str(intake.net_quantity_kg or intake.quantity_kg))
            by_member[intake.membership_id] = (
                by_member.get(intake.membership_id, Decimal("0")) + quantity
            )
        member_ids = sorted(by_member)
        intake_weights = [by_member[member_id] for member_id in member_ids]
        total_intake = sum(intake_weights, Decimal("0"))
        sold_quantity = Decimal(str(sale.quantity_kg))
        line_quantities = [
            (sold_quantity * weight / total_intake).quantize(
                KG, rounding=ROUND_HALF_UP
            )
            for weight in intake_weights
        ]
        quantity_delta = sold_quantity - sum(line_quantities, Decimal("0"))
        line_quantities[-1] += quantity_delta
        gross_allocations = _allocate(gross_total, intake_weights)
        transport_allocations = _allocate(
            Decimal(config.transport_total), gross_allocations
        )
        quality_allocations = _allocate(
            Decimal(config.quality_total), gross_allocations
        )

        manual_by_member: dict[int, list] = {}
        for item in config.manual_deductions:
            if item.membership_id not in by_member:
                raise HTTPException(
                    status_code=422,
                    detail=f"Membership {item.membership_id} has no intake in this sale",
                )
            manual_by_member.setdefault(item.membership_id, []).append(item)

        snapshot = {
            "version": 1,
            "sale_id": sale.id,
            "batch_id": sale.aggregation_batch_id,
            "sale_quantity_kg": str(sold_quantity),
            "unit_price": str(money(sale.unit_price)),
            "gross_total": str(gross_total),
            "verified_funds_total": str(verified),
            "config": {
                "cooperative_fee_percent": str(config.cooperative_fee_percent),
                "transport_total": str(money(config.transport_total)),
                "quality_total": str(money(config.quality_total)),
                "deduct_outstanding_loans": config.deduct_outstanding_loans,
                "manual_deductions": [
                    {
                        "membership_id": item.membership_id,
                        "amount": str(money(item.amount)),
                        "description": item.description,
                    }
                    for item in config.manual_deductions
                ],
            },
            "intakes": [
                {
                    "id": intake.id,
                    "membership_id": intake.membership_id,
                    "gross_quantity_kg": str(intake.quantity_kg),
                    "net_quantity_kg": str(
                        intake.net_quantity_kg or intake.quantity_kg
                    ),
                    "quality_grade": intake.quality_grade,
                }
                for intake in intakes
            ],
        }
        settlement = SettlementRun(
            cooperative_id=cooperative_id,
            sale_id=sale.id,
            currency=sale.currency,
            cooperative_fee_percent=config.cooperative_fee_percent,
            transport_total=money(config.transport_total),
            quality_total=money(config.quality_total),
            gross_total=gross_total,
            verified_funds_total=verified,
            deductions_total=Decimal("0.00"),
            net_total=Decimal("0.00"),
            snapshot_json=json.dumps(snapshot, sort_keys=True, separators=(",", ":")),
            calculated_by=_actor_id(actor),
        )
        db.add(settlement)
        db.flush()

        total_deductions = Decimal("0.00")
        total_net = Decimal("0.00")
        fee_rate = Decimal(config.cooperative_fee_percent) / Decimal("100")
        for index, member_id in enumerate(member_ids):
            gross = gross_allocations[index]
            remaining = gross
            deduction_specs: list[
                tuple[SettlementDeductionType, Decimal, str, int | None]
            ] = []

            def add_deduction(
                kind: SettlementDeductionType,
                requested: Decimal,
                description: str,
                loan_id: int | None = None,
            ) -> None:
                nonlocal remaining
                applied = min(money(requested), remaining)
                if applied > 0:
                    deduction_specs.append((kind, applied, description, loan_id))
                    remaining = money(remaining - applied)

            add_deduction(
                SettlementDeductionType.cooperative_fee,
                gross * fee_rate,
                f"Cooperative fee ({config.cooperative_fee_percent}%)",
            )
            add_deduction(
                SettlementDeductionType.transport,
                transport_allocations[index],
                "Allocated transport cost",
            )
            add_deduction(
                SettlementDeductionType.quality,
                quality_allocations[index],
                "Quality adjustment",
            )
            for manual in manual_by_member.get(member_id, []):
                add_deduction(
                    SettlementDeductionType.manual,
                    Decimal(manual.amount),
                    manual.description,
                )
            if config.deduct_outstanding_loans and remaining > 0:
                loans = (
                    db.query(Loan)
                    .filter(
                        Loan.farmer_id == member_id,
                        Loan.status == LoanStatus.disbursed,
                    )
                    .order_by(Loan.id)
                    .with_for_update()
                    .all()
                )
                # Another settlement may already be going to repay some of
                # them. The loan locks make later calculations wait and see.
                claimed = {
                    loan_id
                    for (loan_id,) in db.query(SettlementDeduction.loan_id)
                    .join(
                        SettlementLine,
                        SettlementDeduction.settlement_line_id == SettlementLine.id,
                    )
                    .filter(
                        SettlementDeduction.loan_id.in_([loan.id for loan in loans]),
                        SettlementLine.paid_at.is_(None),
                    )
                }
                for loan in loans:
                    if loan.id in claimed:
                        continue
                    loan_amount = money(Decimal(str(loan.amount)))
                    if remaining >= loan_amount:
                        add_deduction(
                            SettlementDeductionType.loan,
                            loan_amount,
                            f"Outstanding loan #{loan.id}",
                            loan.id,
                        )

            line_deductions = money(gross - remaining)
            line = SettlementLine(
                settlement_run_id=settlement.id,
                membership_id=member_id,
                quantity_kg=line_quantities[index],
                unit_price=money(sale.unit_price),
                gross_amount=gross,
                deductions_total=line_deductions,
                net_amount=remaining,
                status=SettlementLineStatus.pending,
                payout_reference=f"settlement-{settlement.id}-{member_id}",
            )
            db.add(line)
            db.flush()
            for kind, amount, description, loan_id in deduction_specs:
                db.add(
                    SettlementDeduction(
                        settlement_line_id=line.id,
                        deduction_type=kind,
                        amount=amount,
                        description=description,
                        loan_id=loan_id,
                    )
                )
            total_deductions += line_deductions
            total_net += remaining

        settlement.deductions_total = money(total_deductions)
        settlement.net_total = money(total_net)
        _audit(
            db,
            cooperative_id=cooperative_id,
            actor_id=_actor_id(actor),
            action="settlement.calculated",
            resource_type="settlement",
            resource_id=settlement.id,
            details=f"gross={gross_total};deductions={total_deductions};net={total_net}",
        )
        db.commit()
        return SettlementService.load(db, settlement.id, cooperative_id)

    @staticmethod
    async def disburse(
        db: Session,
        *,
        settlement_id: int,
        cooperative_id: int,
        actor,
        retry_failed: bool = False,
    ) -> tuple[SettlementRun, DisbursementBatch, list[int]]:
        settlement = (
            db.query(SettlementRun)
            .filter(
                SettlementRun.id == settlement_id,
                SettlementRun.cooperative_id == cooperative_id,
            )
            .with_for_update()
            .first()
        )
        if not settlement:
            raise HTTPException(status_code=404, detail="Settlement not found")
        if settlement.status not in (
            SettlementStatus.approved,
            SettlementStatus.partially_paid,
        ):
            raise HTTPException(
                status_code=409,
                detail="Only approved or partially paid settlements can be disbursed",
            )
        previous_batches = (
            db.query(DisbursementBatch)
            .filter(DisbursementBatch.settlement_run_id == settlement.id)
            .count()
        )
        if retry_failed and previous_batches == 0:
            raise HTTPException(
                status_code=409,
                detail="Initial payout must use the disburse endpoint",
            )
        if not retry_failed and previous_batches > 0:
            raise HTTPException(
                status_code=409,
                detail="Use retry-failed to retry a previous payout batch",
            )
        # A line still pending after the first batch has never been sent: it was
        # corrected and approved again since.
        eligible = (
            (SettlementLineStatus.failed, SettlementLineStatus.pending)
            if retry_failed
            else (SettlementLineStatus.pending,)
        )
        lines = (
            db.query(SettlementLine)
            .filter(
                SettlementLine.settlement_run_id == settlement.id,
                SettlementLine.status.in_(eligible),
                SettlementLine.net_amount > 0,
            )
            .order_by(SettlementLine.id)
            .with_for_update()
            .all()
        )
        zero_lines = unfinished_zero_lines(db, settlement.id)
        if not lines and not zero_lines:
            raise HTTPException(
                status_code=409,
                detail=(
                    "No unpaid lines are eligible"
                    if previous_batches == 0
                    else "No failed lines are eligible for retry"
                ),
            )
        SettlementService._require_current_loans(
            db, settlement, lines + zero_lines, actor=actor
        )
        attempt = previous_batches + 1
        batch = DisbursementBatch(
            settlement_run_id=settlement.id,
            status=DisbursementBatchStatus.processing,
            attempt_number=attempt,
            created_by=_actor_id(actor),
            started_at=datetime.utcnow(),
        )
        db.add(batch)
        db.flush()
        transactions: list[Transaction] = []
        for line in lines:
            tx = Transaction(
                farmer_id=line.membership_id,
                settlement_line_id=line.id,
                disbursement_batch_id=batch.id,
                transaction_type=TransactionType.settlement_payout,
                amount=line.net_amount,
                currency=settlement.currency,
                status=TransactionStatus.pending,
                provider_payment_ref=unused_payout_reference(db, line.id),
                payee_phone=line.membership.phone,
                description=f"Settlement #{settlement.id} line #{line.id}",
            )
            line.status = SettlementLineStatus.processing
            line.last_error = None
            db.add(tx)
            db.flush()
            transactions.append(tx)
        settlement.status = SettlementStatus.processing
        _audit(
            db,
            cooperative_id=cooperative_id,
            actor_id=_actor_id(actor),
            action="settlement.disbursement_started",
            resource_type="disbursement_batch",
            resource_id=batch.id,
            details=(
                f"attempt={attempt};lines={len(lines)};zero_lines={len(zero_lines)}"
            ),
        )
        # Lines fully consumed by deductions have nothing to send, so they and
        # the loans they repay are finished here.
        refresh_rollups(db, settlement, batch.id)
        attempted = sorted(line.id for line in lines + zero_lines)
        zero_line_members = [line.membership_id for line in zero_lines]
        transaction_ids = [tx.id for tx in transactions]
        batch_id = batch.id
        db.commit()
        for membership_id in zero_line_members:
            refresh_trust_score(db, membership_id)

        if transaction_ids:
            try:
                account_number, wallet_error = (
                    await get_payment_provider().resolve_verified_account(None)
                )
            except Exception:
                logger.exception("Wallet check failed for settlement %s", settlement_id)
                account_number, wallet_error = None, "Payment provider unavailable"
            for transaction_id in transaction_ids:
                if wallet_error:
                    # Nothing was sent, so this is a definite failure.
                    finalize_transaction(
                        db, transaction_id, status="failed", reason=wallet_error
                    )
                    continue
                await send_payout(
                    db,
                    transaction_id,
                    reference=f"AgroOS settlement #{settlement_id}",
                    account_number=account_number,
                )

        db.expire_all()
        return (
            SettlementService.load(db, settlement_id, cooperative_id),
            db.get(DisbursementBatch, batch_id),
            attempted,
        )

    @staticmethod
    def _require_current_loans(
        db: Session, settlement: SettlementRun, lines: list[SettlementLine], *, actor
    ) -> None:
        """Stop a payout whose loan deductions no longer match the loans.

        The loan rows stay locked until the caller commits, so a member cannot
        start repaying one of them in the meantime.
        """
        line_by_id = {line.id: line for line in lines}
        deductions = loan_deductions(db, list(line_by_id))
        loans = {
            loan.id: loan
            for loan in db.query(Loan)
            .filter(Loan.id.in_([deduction.loan_id for deduction in deductions]))
            .order_by(Loan.farmer_id, Loan.id)  # Same order as calculate.
            .populate_existing()
            .with_for_update()
        }
        outdated: list[SettlementDeduction] = []
        for deduction in deductions:
            loan = loans[deduction.loan_id]
            if loan.status != LoanStatus.disbursed or money(loan.amount) != money(
                deduction.amount
            ):
                outdated.append(deduction)
                continue
            other_settlement = loan_payout_in_flight(
                db, loan.id, excluding_line_id=deduction.settlement_line_id
            )
            if other_settlement is not None:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Loan #{loan.id} is already being repaid by settlement "
                        f"#{other_settlement}. Reconcile that settlement first."
                    ),
                )
            member_is_paying = (
                db.query(Transaction.id)
                .filter(
                    Transaction.loan_id == loan.id,
                    Transaction.transaction_type == TransactionType.repayment,
                    Transaction.status == TransactionStatus.pending,
                    Transaction.action_expires_at > datetime.utcnow(),
                )
                .first()
            )
            if member_is_paying:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"The member is repaying loan #{loan.id} now. "
                        "Try again in a few minutes."
                    ),
                )
        if not outdated:
            return

        # Give the withheld money back to the member. That raises the payout,
        # so it has to be approved again.
        for deduction in outdated:
            line = line_by_id[deduction.settlement_line_id]
            line.deductions_total = money(line.deductions_total - deduction.amount)
            line.net_amount = money(line.net_amount + deduction.amount)
            if line.status == SettlementLineStatus.paid:
                line.status = SettlementLineStatus.pending
            settlement.deductions_total = money(
                settlement.deductions_total - deduction.amount
            )
            settlement.net_total = money(settlement.net_total + deduction.amount)
            db.delete(deduction)
        settlement.status = SettlementStatus.draft
        settlement.submitted_at = None
        settlement.approved_by = None
        settlement.approved_at = None
        loan_list = ", ".join(f"#{deduction.loan_id}" for deduction in outdated)
        _audit(
            db,
            cooperative_id=settlement.cooperative_id,
            actor_id=_actor_id(actor),
            action="settlement.loan_deductions_removed",
            resource_type="settlement",
            resource_id=settlement.id,
            details=f"loans={loan_list};net_total={settlement.net_total}",
        )
        db.commit()
        raise HTTPException(
            status_code=409,
            detail=(
                f"Loan {loan_list} no longer needs this deduction, so the amount "
                "was added back to the member's payout. Submit and approve the "
                "settlement again before paying."
            ),
        )

    @staticmethod
    def _repair_unsynced_lines(db: Session, settlement_id: int) -> list[int]:
        """Finish lines left behind although their payout is already final.

        Webhooks used to complete the transaction without updating the line,
        and lines with nothing to transfer never repaid their loans.
        """
        repaired: list[int] = []
        settlement = lock_settlement(db, settlement_id)
        if settlement.status in (
            SettlementStatus.processing,
            SettlementStatus.partially_paid,
            SettlementStatus.completed,
        ):
            finished = finish_zero_lines(db, settlement)
            repaired += [line.id for line in finished]
            if finished:
                refresh_rollups(db, settlement)
        db.commit()

        unsynced = (
            db.query(Transaction.id, Transaction.status, Transaction.amount)
            .join(SettlementLine, Transaction.settlement_line_id == SettlementLine.id)
            .filter(
                SettlementLine.settlement_run_id == settlement_id,
                SettlementLine.status == SettlementLineStatus.processing,
                Transaction.status != TransactionStatus.pending,
            )
            .order_by(Transaction.id)
            .all()
        )
        for transaction_id, status, amount in unsynced:
            result = finalize_transaction(
                db, transaction_id, status=status.value, amount=amount
            )
            line = db.get(SettlementLine, result.transaction.settlement_line_id)
            if line.status != SettlementLineStatus.processing:
                repaired.append(line.id)
        return repaired

    @staticmethod
    async def reconcile(
        db: Session,
        *,
        settlement_id: int,
        cooperative_id: int,
        actor,
    ) -> tuple[SettlementRun, list[int]]:
        settlement = SettlementService.load(db, settlement_id, cooperative_id)
        reconciled = SettlementService._repair_unsynced_lines(db, settlement.id)
        pending = [
            transaction_id
            for (transaction_id,) in db.query(Transaction.id)
            .join(SettlementLine, Transaction.settlement_line_id == SettlementLine.id)
            .filter(
                SettlementLine.settlement_run_id == settlement.id,
                Transaction.status == TransactionStatus.pending,
            )
            .order_by(Transaction.id)
        ]
        if not pending and not reconciled:
            return settlement, []
        for transaction_id in pending:
            result = await check_transaction(db, transaction_id)
            if result.outcome in ("completed", "failed"):
                reconciled.append(result.transaction.settlement_line_id)
        _audit(
            db,
            cooperative_id=cooperative_id,
            actor_id=_actor_id(actor),
            action="settlement.reconciled",
            resource_type="settlement",
            resource_id=settlement.id,
            details=f"lines={','.join(map(str, reconciled))}",
        )
        db.commit()
        return SettlementService.load(db, settlement.id, cooperative_id), reconciled
