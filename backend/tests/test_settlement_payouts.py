"""Settlement payouts and the loans they deduct."""

from decimal import Decimal
from itertools import count

import pytest

from app.models.models import (
    AdminAuditLog,
    AggregationBatch,
    Buyer,
    BuyerPaymentReceipt,
    LoanStatus,
    ProduceIntake,
    ProduceSale,
    ProduceSaleStatus,
    ReceiptStatus,
    SettlementLine,
    SettlementLineStatus,
    SettlementRun,
    SettlementStatus,
    Transaction,
    TransactionStatus,
    TransactionType,
)
from tests.test_payment_outcomes import _loan, _webhook

_numbers = count(1)


@pytest.fixture()
def second(client, cooperative):
    response = client.post(
        "/farmers/",
        json={
            "name": "Ama Owusu",
            "phone": "+233551000099",
            "cooperative_id": cooperative["id"],
            "crop_type": "Cocoa",
        },
    )
    return response.json()


def _settle(client, db, members, *, amount=100, approve=True, status=201):
    """Sell ``amount`` GHS of produce per member and calculate the settlement."""
    number = next(_numbers)
    coop_id = members[0]["cooperative_id"]
    batch = AggregationBatch(
        cooperative_id=coop_id,
        code=f"LOT-{number}",
        crop_type="Cocoa",
        status="sold",
        total_quantity_kg=amount * len(members),
        created_by="t",
    )
    buyer = Buyer(cooperative_id=coop_id, name=f"Buyer {number}", created_by="t")
    db.add_all([batch, buyer])
    db.flush()
    gross = amount * len(members)
    sale = ProduceSale(
        cooperative_id=coop_id,
        aggregation_batch_id=batch.id,
        buyer_id=buyer.id,
        quantity_kg=gross,
        unit_price=1,
        gross_amount=gross,
        status=ProduceSaleStatus.confirmed,
        created_by="t",
    )
    db.add(sale)
    db.flush()
    for member in members:
        db.add(
            ProduceIntake(
                cooperative_id=coop_id,
                membership_id=member["id"],
                aggregation_batch_id=batch.id,
                crop_type="Cocoa",
                quantity_kg=amount,
                net_quantity_kg=amount,
                created_by="t",
            )
        )
    db.add(
        BuyerPaymentReceipt(
            cooperative_id=coop_id,
            sale_id=sale.id,
            amount=gross,
            reference=f"RECEIPT-{number}",
            submitted_by="t",
            status=ReceiptStatus.verified,
        )
    )
    db.commit()
    response = client.post(
        f"/settlements/sales/{sale.id}/calculate",
        params={"cooperative_id": coop_id},
        json={"deduct_outstanding_loans": True},
    )
    assert response.status_code == status, response.text
    settlement = db.get(SettlementRun, response.json()["id"])
    if approve:
        _approve(client, settlement)
        db.refresh(settlement)
    return settlement


def _post(client, settlement, action):
    return client.post(
        f"/settlements/{settlement.id}/{action}",
        params={"cooperative_id": settlement.cooperative_id},
    )


def _approve(client, settlement):
    for step in ("submit", "approve"):
        response = _post(client, settlement, step)
        assert response.status_code == 200, response.text


def _payouts(db, settlement):
    return (
        db.query(Transaction)
        .join(SettlementLine, Transaction.settlement_line_id == SettlementLine.id)
        .filter(SettlementLine.settlement_run_id == settlement.id)
        .order_by(Transaction.id)
        .all()
    )


def _confirm(db, tx, **kwargs):
    return _webhook(db, tx.provider_payment_ref, amount=str(tx.amount), **kwargs)


def _audit_actions(db):
    return [action for (action,) in db.query(AdminAuditLog.action)]


def test_timeout_is_reconciled_by_our_reference_and_not_resent(
    client, db, farmer, provider
):
    settlement = _settle(client, db, [farmer])
    provider["initiate_transfer"].return_value = {
        "success": False,
        "outcome_unknown": True,
        "message": "slow",
    }
    assert _post(client, settlement, "disburse").status_code == 200
    (tx,) = _payouts(db, settlement)
    assert tx.status == TransactionStatus.pending
    assert _post(client, settlement, "retry-failed").status_code == 409

    provider["transfer_status"].return_value = {"status": "completed", "amount": 100}
    _post(client, settlement, "reconcile")
    lookup = provider["transfer_status"].await_args.kwargs
    assert (lookup["reference"], lookup["id_type"]) == (tx.provider_payment_ref, "1")
    db.refresh(settlement)
    assert settlement.status == SettlementStatus.completed
    provider["initiate_transfer"].assert_awaited_once()


def test_payout_reference_does_not_collide_with_an_earlier_settlement(
    client, db, farmer, provider
):
    settlement = _settle(client, db, [farmer])
    (line,) = settlement.lines
    db.add(
        Transaction(
            farmer_id=farmer["id"],
            transaction_type=TransactionType.settlement_payout,
            amount=1,
            provider_payment_ref=(
                f"{settlement.id % 10000:04d}{line.id % 10000:04d}0001"
            ),
        )
    )
    db.commit()
    assert _post(client, settlement, "disburse").status_code == 200


def test_two_settlements_never_deduct_the_same_loan(client, db, farmer):
    _loan(db, farmer, LoanStatus.disbursed, amount=40)
    first = _settle(client, db, [farmer], approve=False)
    second = _settle(client, db, [farmer], approve=False)
    assert (first.net_total, second.net_total) == (Decimal("60"), Decimal("100"))


@pytest.mark.parametrize("legacy", [False, True])
def test_settlement_consumed_by_a_loan_completes_without_a_transfer(
    client, db, farmer, provider, legacy
):
    loan = _loan(db, farmer, LoanStatus.disbursed, amount=100)
    settlement = _settle(client, db, [farmer])
    if legacy:
        # How these lines were stored before, which left settlements stuck.
        settlement.lines[0].status = SettlementLineStatus.paid
        db.commit()

    response = _post(client, settlement, "disburse")
    assert response.status_code == 200, response.text
    assert response.json()["settlement"]["status"] == "completed"
    assert response.json()["disbursement_batch"]["status"] == "completed"
    provider["initiate_transfer"].assert_not_awaited()
    db.refresh(loan)
    assert loan.status == LoanStatus.repaid
    assert _post(client, settlement, "disburse").status_code == 409


def test_mixed_settlement_repays_the_consumed_line_and_pays_the_other(
    client, db, farmer, second, provider
):
    loan = _loan(db, farmer, LoanStatus.disbursed, amount=100)
    settlement = _settle(client, db, [farmer, second])
    response = _post(client, settlement, "disburse")
    assert len(response.json()["attempted_line_ids"]) == 2
    assert response.json()["settlement"]["status"] == "processing"
    db.refresh(loan)
    assert loan.status == LoanStatus.repaid

    (tx,) = _payouts(db, settlement)
    _confirm(db, tx)
    db.refresh(settlement)
    assert settlement.status == SettlementStatus.completed


def test_reconcile_repays_loans_missed_by_a_completed_settlement(
    client, db, farmer, provider
):
    loan = _loan(db, farmer, LoanStatus.disbursed, amount=100)
    settlement = _settle(client, db, [farmer])
    settlement.lines[0].status = SettlementLineStatus.paid
    settlement.status = SettlementStatus.completed
    db.commit()
    assert _post(client, settlement, "reconcile").status_code == 200
    db.refresh(loan)
    assert loan.status == LoanStatus.repaid


def test_loan_repaid_before_the_payout_is_returned_to_the_member(
    client, db, farmer, provider
):
    loan = _loan(db, farmer, LoanStatus.disbursed, amount=40)
    settlement = _settle(client, db, [farmer])
    loan.status = LoanStatus.repaid
    db.commit()

    refused = _post(client, settlement, "disburse")
    assert refused.status_code == 409
    provider["initiate_transfer"].assert_not_awaited()
    db.expire_all()
    # A bigger payout needs a new approval.
    assert settlement.status == SettlementStatus.draft
    assert (settlement.deductions_total, settlement.net_total) == (0, 100)
    assert "settlement.loan_deductions_removed" in _audit_actions(db)

    _approve(client, settlement)
    assert _post(client, settlement, "disburse").status_code == 200
    assert provider["initiate_transfer"].await_args.kwargs["amount"] == 100


def test_loan_repaid_before_a_retry_is_returned_to_the_member(
    client, db, farmer, second, provider
):
    loan = _loan(db, farmer, LoanStatus.disbursed, amount=40)
    settlement = _settle(client, db, [farmer, second])
    _post(client, settlement, "disburse")
    first, other = _payouts(db, settlement)
    _confirm(db, first, status=0)
    _confirm(db, other)
    loan.status = LoanStatus.repaid
    db.commit()

    assert _post(client, settlement, "retry-failed").status_code == 409
    db.expire_all()
    assert settlement.status == SettlementStatus.draft
    _approve(client, settlement)
    assert _post(client, settlement, "retry-failed").status_code == 200
    assert provider["initiate_transfer"].await_args.kwargs["amount"] == 100
    _confirm(db, _payouts(db, settlement)[-1])
    db.refresh(settlement)
    assert settlement.status == SettlementStatus.completed


def test_loan_is_taken_by_one_repayment_at_a_time(client, db, farmer, provider):
    loan = _loan(db, farmer, LoanStatus.disbursed, amount=40)
    settlement = _settle(client, db, [farmer])
    # The member is approving a repayment prompt.
    client.post(f"/loans/{loan.id}/repay")
    blocked = _post(client, settlement, "disburse")
    assert blocked.status_code == 409
    assert "repaying loan" in blocked.json()["detail"]
    provider["initiate_transfer"].assert_not_awaited()

    tx = db.query(Transaction).one()
    _confirm(db, tx, status=0)
    assert _post(client, settlement, "disburse").status_code == 200
    provider["initiate_payment"].reset_mock()
    blocked = client.post(f"/loans/{loan.id}/repay")
    assert blocked.status_code == 409
    assert "produce sale" in blocked.json()["detail"]
    provider["initiate_payment"].assert_not_awaited()


def test_loan_repaid_while_the_payout_was_moving_is_flagged(
    client, db, farmer, provider
):
    loan = _loan(db, farmer, LoanStatus.disbursed, amount=40)
    settlement = _settle(client, db, [farmer])
    _post(client, settlement, "disburse")
    loan.status = LoanStatus.repaid
    db.commit()
    _confirm(db, _payouts(db, settlement)[0])
    db.refresh(settlement)
    assert settlement.status == SettlementStatus.completed
    assert "payment.needs_review" in _audit_actions(db)


def test_transaction_reconcile_finishes_the_settlement(client, db, farmer, provider):
    loan = _loan(db, farmer, LoanStatus.disbursed, amount=40)
    settlement = _settle(client, db, [farmer])
    _post(client, settlement, "disburse")
    (tx,) = _payouts(db, settlement)
    provider["transfer_status"].return_value = {"status": "completed", "amount": 60}
    response = client.post(f"/transactions/{tx.id}/reconcile")
    assert response.json()["transaction"]["status"] == "completed"
    db.expire_all()
    assert settlement.lines[0].status == SettlementLineStatus.paid
    assert settlement.status == SettlementStatus.completed
    assert loan.status == LoanStatus.repaid


@pytest.mark.parametrize(
    ("retried", "action"),
    [(False, "payment.late_success"), (True, "payment.needs_review")],
)
def test_late_success_on_a_failed_settlement_payout_is_kept(
    client, db, farmer, provider, retried, action
):
    settlement = _settle(client, db, [farmer])
    _post(client, settlement, "disburse")
    (first,) = _payouts(db, settlement)
    _confirm(db, first, status=0)
    if retried:
        provider["initiate_transfer"].return_value = {"success": True}
        assert _post(client, settlement, "retry-failed").status_code == 200

    _confirm(db, first)
    db.expire_all()
    assert first.status == TransactionStatus.completed
    assert settlement.status == SettlementStatus.completed
    assert action in _audit_actions(db)

    if retried:
        # The retry failing afterwards must not undo the completed payout.
        _confirm(db, _payouts(db, settlement)[-1], status=0)
        db.expire_all()
        assert settlement.status == SettlementStatus.completed
