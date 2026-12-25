"""PostgreSQL-only checks that concurrent payment work settles things once."""

import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.database.db import Base
from app.models.models import (
    AdminAuditLog,
    AggregationBatch,
    Buyer,
    BuyerPaymentReceipt,
    Cooperative,
    CooperativeMembership,
    Farmer,
    Loan,
    LoanStatus,
    ProduceIntake,
    ProduceSale,
    ProduceSaleStatus,
    ReceiptStatus,
    SettlementDeduction,
    SettlementDeductionType,
    Transaction,
    TransactionStatus,
    TransactionType,
)
from app.schemas.schemas import SettlementCalculate
from app.services.settlement_service import SettlementService
from app.services.transaction_finalizer import finalize_transaction

DATABASE_URL = os.environ.get("POSTGRES_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="POSTGRES_TEST_DATABASE_URL is required",
)


@pytest.fixture()
def sessions():
    schema = f"agro_payments_{uuid4().hex}"
    admin_engine = create_engine(DATABASE_URL)
    with admin_engine.begin() as connection:
        connection.execute(CreateSchema(schema))
    engine = create_engine(
        DATABASE_URL,
        # A deadlock or a missing commit should fail the test, not hang it.
        connect_args={"options": f"-csearch_path={schema} -clock_timeout=15000"},
    )
    try:
        Base.metadata.create_all(engine)
        yield sessionmaker(bind=engine, expire_on_commit=False)
    finally:
        engine.dispose()
        with admin_engine.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin_engine.dispose()


@pytest.fixture()
def member(sessions):
    """A member with an outstanding loan of GHS 40."""
    with sessions() as db:
        cooperative = Cooperative(name="Locking Cooperative", currency="GHS")
        person = Farmer(name="Ama", phone="+233551000001")
        db.add_all([cooperative, person])
        db.flush()
        membership = CooperativeMembership(
            farmer_id=person.id, cooperative_id=cooperative.id
        )
        db.add(membership)
        db.flush()
        loan = Loan(farmer_id=membership.id, amount=40, status=LoanStatus.disbursed)
        db.add(loan)
        db.commit()
        return cooperative.id, membership.id, loan.id


def _sale(db, cooperative_id, membership_id, number):
    batch = AggregationBatch(
        cooperative_id=cooperative_id,
        code=f"LOT-{number}",
        crop_type="Cocoa",
        status="sold",
        total_quantity_kg=100,
        created_by="t",
    )
    buyer = Buyer(cooperative_id=cooperative_id, name=f"Buyer {number}", created_by="t")
    db.add_all([batch, buyer])
    db.flush()
    sale = ProduceSale(
        cooperative_id=cooperative_id,
        aggregation_batch_id=batch.id,
        buyer_id=buyer.id,
        quantity_kg=100,
        unit_price=1,
        gross_amount=100,
        status=ProduceSaleStatus.confirmed,
        created_by="t",
    )
    db.add(sale)
    db.flush()
    db.add_all(
        [
            ProduceIntake(
                cooperative_id=cooperative_id,
                membership_id=membership_id,
                aggregation_batch_id=batch.id,
                crop_type="Cocoa",
                quantity_kg=100,
                net_quantity_kg=100,
                created_by="t",
            ),
            BuyerPaymentReceipt(
                cooperative_id=cooperative_id,
                sale_id=sale.id,
                amount=100,
                reference=f"RECEIPT-{number}",
                submitted_by="t",
                status=ReceiptStatus.verified,
            ),
        ]
    )
    db.commit()
    return sale.id


def test_concurrent_settlements_deduct_a_loan_once(sessions, member):
    cooperative_id, membership_id, loan_id = member
    with sessions() as db:
        sale_ids = [
            _sale(db, cooperative_id, membership_id, number) for number in range(2)
        ]

    def calculate(sale_id):
        with sessions() as db:
            SettlementService.calculate(
                db,
                sale_id=sale_id,
                cooperative_id=cooperative_id,
                config=SettlementCalculate(deduct_outstanding_loans=True),
                actor=None,
            )

    with ThreadPoolExecutor(max_workers=2) as executor:
        list(executor.map(calculate, sale_ids))

    with sessions() as db:
        deductions = (
            db.query(SettlementDeduction)
            .filter(
                SettlementDeduction.deduction_type == SettlementDeductionType.loan,
                SettlementDeduction.loan_id == loan_id,
            )
            .count()
        )
    assert deductions == 1


def test_duplicate_repayment_notifications_settle_once(sessions, member):
    _, membership_id, loan_id = member
    with sessions() as db:
        tx = Transaction(
            farmer_id=membership_id,
            loan_id=loan_id,
            transaction_type=TransactionType.repayment,
            amount=40,
            currency="GHS",
            status=TransactionStatus.pending,
            provider_payment_ref="repay-1",
        )
        db.add(tx)
        db.commit()
        transaction_id = tx.id

    def notify(_):
        with sessions() as db:
            return finalize_transaction(
                db, transaction_id, status="completed", amount=40
            ).outcome

    with ThreadPoolExecutor(max_workers=4) as executor:
        outcomes = list(executor.map(notify, range(4)))

    assert sorted(outcomes) == ["completed", "unchanged", "unchanged", "unchanged"]
    with sessions() as db:
        assert db.get(Loan, loan_id).status == LoanStatus.repaid
        assert db.query(AdminAuditLog).count() == 0
