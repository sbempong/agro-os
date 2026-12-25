"""A payment must end up right whichever way, and however late, we hear about it."""

import asyncio
from datetime import datetime, timedelta

import pytest
from fastapi import BackgroundTasks

from app.models.models import (
    AdminAuditLog,
    Loan,
    LoanStatus,
    PaymentWebhookEvent,
    Transaction,
    TransactionStatus,
    TransactionType,
    TrustScore,
)
from app.routes.webhooks import _process_payment_payload
from app.services import loan_ledger
from tests.test_webhooks import _make_payment_payload

PENDING = {"status": "pending", "raw": {}}


def _loan(db, farmer, status=LoanStatus.approved, amount=250.0):
    loan = Loan(farmer_id=farmer["id"], amount=amount, status=status)
    db.add(loan)
    db.commit()
    return loan


def _tx(db, farmer, kind, *, loan=None, amount=250.0, **fields):
    tx = Transaction(
        farmer_id=farmer["id"],
        transaction_type=kind,
        loan_id=loan.id if loan else None,
        amount=amount,
        **{"status": TransactionStatus.pending, **fields},
    )
    if loan:
        tx.description = loan_ledger.loan_transaction_description(loan.id, kind)
    db.add(tx)
    db.commit()
    return tx


def _webhook(db, reference, amount="250.00", status=1, **data):
    payload = _make_payment_payload(reference, status=status, amount=amount)
    payload["data"].update(data)
    tasks = BackgroundTasks()
    result = _process_payment_payload(payload, db, tasks, signature_valid=True)
    return result, tasks.tasks


def _actions(db):
    return [action for (action,) in db.query(AdminAuditLog.action)]


def _payouts(db, loan):
    return (
        db.query(Transaction)
        .filter(
            Transaction.loan_id == loan.id,
            Transaction.transaction_type == TransactionType.payout,
        )
        .order_by(Transaction.id)
        .all()
    )


# --- Loan payouts -----------------------------------------------------------


@pytest.mark.parametrize(
    "timeout",
    [
        {"return_value": {"success": False, "outcome_unknown": True, "message": "slow"}},
        {"side_effect": TimeoutError("slow")},
    ],
)
def test_loan_payout_timeout_is_checked_before_paying_again(
    client, db, farmer, provider, timeout
):
    loan = _loan(db, farmer)
    provider["initiate_transfer"].configure_mock(**timeout)

    for _ in range(2):
        assert client.post(f"/loans/{loan.id}/disburse").status_code == 200

    provider["initiate_transfer"].assert_awaited_once()
    (payout,) = _payouts(db, loan)
    assert payout.status == TransactionStatus.pending
    lookup = provider["transfer_status"].await_args.kwargs
    assert (lookup["reference"], lookup["id_type"]) == (payout.provider_payment_ref, "1")

    provider["transfer_status"].return_value = {"status": "completed", "amount": 250}
    assert client.post(f"/loans/{loan.id}/disburse").json()["status"] == "disbursed"
    provider["initiate_transfer"].assert_awaited_once()


@pytest.mark.parametrize("legacy", [False, True])
def test_payout_webhook_finds_the_loan_by_our_reference(
    client, db, farmer, provider, legacy
):
    loan = _loan(db, farmer)
    if legacy:
        reference = "070000000001"
        _tx(
            db, farmer, TransactionType.payout, loan=loan, provider_transfer_ref=reference
        )
    else:
        client.post(f"/loans/{loan.id}/disburse")
        reference = provider["initiate_transfer"].await_args.kwargs["external_ref"]

    result, tasks = _webhook(db, reference)

    assert result["message"] == "Payout confirmed"
    assert tasks == []
    db.refresh(loan)
    assert loan.status == LoanStatus.disbursed


def test_legacy_loan_payout_is_checked_by_both_reference_kinds(
    client, db, farmer, provider
):
    loan = _loan(db, farmer)
    _tx(db, farmer, TransactionType.payout, loan=loan, provider_transfer_ref="OLD")

    async def status(*, reference, id_type, account_number):
        assert reference == "OLD"
        return {"status": "completed", "amount": 250} if id_type == "2" else PENDING

    provider["transfer_status"].side_effect = status
    response = client.get(f"/loans/{loan.id}/disbursement-status")
    assert response.json()["loan_status"] == "disbursed"


def test_payout_recorded_as_failed_is_completed_by_a_late_success(db, farmer):
    loan = _loan(db, farmer)
    payout = _tx(
        db,
        farmer,
        TransactionType.payout,
        loan=loan,
        status=TransactionStatus.failed,
        provider_payment_ref="late-payout",
    )
    _webhook(db, "late-payout")
    db.refresh(loan)
    db.refresh(payout)
    assert payout.status == TransactionStatus.completed
    assert loan.status == LoanStatus.disbursed
    assert _actions(db) == ["payment.late_success"]


def test_late_success_after_a_second_payout_is_flagged_for_review(db, farmer):
    loan = _loan(db, farmer, LoanStatus.disbursed)
    for reference, status in (
        ("first", TransactionStatus.failed),
        ("second", TransactionStatus.completed),
    ):
        _tx(
            db,
            farmer,
            TransactionType.payout,
            loan=loan,
            status=status,
            provider_payment_ref=reference,
        )
    _webhook(db, "first")
    entry = db.query(AdminAuditLog).one()
    assert entry.action == "payment.needs_review"
    assert "paid twice" in entry.details


# --- Collections ------------------------------------------------------------


def test_late_success_completes_an_expired_repayment_once(client, db, farmer):
    loan = _loan(db, farmer, LoanStatus.disbursed)
    tx = _tx(
        db,
        farmer,
        TransactionType.repayment,
        loan=loan,
        provider_payment_ref="late-repayment",
        customer_action="approval",
        action_expires_at=datetime.utcnow() - timedelta(seconds=1),
    )
    client.get("/transactions/", params={"cooperative_id": farmer["cooperative_id"]})
    db.refresh(tx)
    assert (tx.status, tx.customer_action) == (TransactionStatus.failed, "expired")

    wrong, _ = _webhook(db, "late-repayment", amount="200.00")
    assert wrong["message"] == "amount mismatch"
    db.refresh(loan)
    assert loan.status == LoanStatus.disbursed

    _, first = _webhook(db, "late-repayment")
    _, second = _webhook(db, "late-repayment")
    db.refresh(loan)
    db.refresh(tx)
    assert (tx.status, loan.status) == (TransactionStatus.completed, LoanStatus.repaid)
    assert len(first) == 1 and second == []
    assert db.query(TrustScore).filter_by(farmer_id=farmer["id"]).count() == 1


def test_second_repayment_of_a_repaid_loan_is_recorded_for_refund(db, farmer):
    loan = _loan(db, farmer, LoanStatus.repaid)
    tx = _tx(
        db,
        farmer,
        TransactionType.repayment,
        loan=loan,
        status=TransactionStatus.failed,
        customer_action="expired",
        provider_payment_ref="double",
    )
    _webhook(db, "double")
    db.refresh(tx)
    assert tx.status == TransactionStatus.completed
    assert _actions(db) == ["payment.needs_review"]


def _expired_repayment(db, farmer):
    loan = _loan(db, farmer, LoanStatus.disbursed)
    _tx(
        db,
        farmer,
        TransactionType.repayment,
        loan=loan,
        status=TransactionStatus.failed,
        customer_action="expired",
        provider_payment_ref="earlier",
    )
    return loan


def test_new_repayment_first_checks_the_expired_one(client, db, farmer, provider):
    loan = _expired_repayment(db, farmer)
    provider["payment_status"].return_value = {"status": "completed", "amount": 250}
    response = client.post(f"/loans/{loan.id}/repay")
    assert response.json()["status"] == "repaid"
    provider["initiate_payment"].assert_not_awaited()


def test_new_repayment_waits_when_the_expired_one_cannot_be_checked(
    client, db, farmer, provider
):
    loan = _expired_repayment(db, farmer)
    provider["payment_status"].return_value = {**PENDING, "unavailable": True}
    assert client.post(f"/loans/{loan.id}/repay").status_code == 503
    provider["initiate_payment"].assert_not_awaited()


def test_new_repayment_starts_when_the_expired_one_was_not_paid(
    client, db, farmer, provider
):
    loan = _expired_repayment(db, farmer)
    provider["payment_status"].return_value = {"status": "failed"}
    client.post(f"/loans/{loan.id}/repay")
    provider["initiate_payment"].assert_awaited_once()


def test_collection_timeout_keeps_the_attempt_open(client, db, farmer, provider):
    provider["initiate_payment"].return_value = {
        "success": False,
        "outcome": "failed",
        "outcome_unknown": True,
        "message": "slow",
    }
    loan = _loan(db, farmer, LoanStatus.disbursed)
    assert client.post(f"/loans/{loan.id}/repay").status_code == 200
    dues = client.post(
        "/transactions/dues/collect", json={"farmer_id": farmer["id"], "amount": 20}
    )
    assert dues.json()["status"] == "pending"
    assert {
        (tx.status, tx.customer_action) for tx in db.query(Transaction)
    } == {(TransactionStatus.pending, "initiating")}


def test_pending_webhook_settles_nothing(db, farmer):
    tx = _tx(db, farmer, TransactionType.dues, provider_payment_ref="waiting")
    result, tasks = _webhook(db, "waiting", txstatus=0)
    db.refresh(tx)
    assert tx.status == TransactionStatus.pending
    assert result["message"] == "Payment is still pending"
    assert tasks == []
    assert db.query(PaymentWebhookEvent).one().processed is False


# --- Staff reconciliation ---------------------------------------------------


def test_reconcile_refuses_a_different_amount(client, db, farmer, provider):
    loan = _loan(db, farmer, LoanStatus.disbursed)
    tx = _tx(
        db, farmer, TransactionType.repayment, loan=loan, provider_payment_ref="short"
    )
    provider["payment_status"].return_value = {"status": "completed", "amount": "25"}
    body = client.post(f"/transactions/{tx.id}/reconcile").json()
    assert body["outcome"] == "amount_mismatch"
    assert body["transaction"]["status"] == "pending"
    db.refresh(loan)
    assert loan.status == LoanStatus.disbursed


def test_reconcile_reports_an_unreachable_provider(client, db, farmer, provider):
    tx = _tx(db, farmer, TransactionType.dues, provider_payment_ref="offline")
    provider["payment_status"].side_effect = TimeoutError
    assert client.post(f"/transactions/{tx.id}/reconcile").status_code == 502


def test_listing_checks_a_bounded_batch_at_once(client, db, farmer, provider):
    for index in range(12):
        _tx(
            db,
            farmer,
            TransactionType.dues,
            provider_payment_ref=f"stale-{index}",
            customer_action="initiating",
            action_expires_at=datetime.utcnow() - timedelta(minutes=index + 1),
        )
    running = peak = 0

    async def status(**_kwargs):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01)
        running -= 1
        return {"status": "completed", "amount": 250}

    provider["payment_status"].side_effect = status
    url = f"/transactions/?cooperative_id={farmer['cooperative_id']}"
    first = client.get(url).json()
    assert provider["payment_status"].await_count == peak == 10
    assert sum(row["status"] == "completed" for row in first) == 10
    assert all(row["status"] == "completed" for row in client.get(url).json())


def test_payout_reference_skips_one_already_used(db, farmer, monkeypatch):
    _tx(db, farmer, TransactionType.payout, provider_payment_ref="070000000001")
    references = iter(["070000000001", "070000000002"])
    monkeypatch.setattr(
        loan_ledger, "disburse_external_ref", lambda _id: next(references)
    )
    assert loan_ledger.unused_payout_reference(db, 7) == "070000000002"
