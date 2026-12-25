import asyncio
from datetime import date

import pytest

from app.models.models import AdminAuditLog
from app.models.wage_payout import PayoutStatus
from app.services import payroll_service
from app.services.communications_service import CommunicationsService


def test_payroll_summary(auth_client, test_cooperative):
    worker = auth_client.post(
        f"/workers/?cooperative_id={test_cooperative.id}",
        json={"name": "Pay Worker", "phone": "0241112250", "wage_rate": 50.0},
    ).json()
    auth_client.post(
        f"/attendance/?cooperative_id={test_cooperative.id}",
        json={"worker_id": worker["id"], "date": "2026-09-01", "shift": "morning", "hours_worked": 4.0},
    )
    res = auth_client.get(
        f"/payroll/summary?cooperative_id={test_cooperative.id}&period_start=2026-09-01&period_end=2026-09-30"
    )
    assert res.status_code == 200
    data = res.json()
    assert data["total_workers"] >= 1
    assert data["total_gross"] >= 0


def test_approve_payroll(auth_client, test_cooperative):
    worker = auth_client.post(
        f"/workers/?cooperative_id={test_cooperative.id}",
        json={"name": "Approve Me", "phone": "0241112251", "wage_rate": 45.0},
    ).json()
    auth_client.post(
        f"/attendance/?cooperative_id={test_cooperative.id}",
        json={"worker_id": worker["id"], "date": "2026-09-01", "shift": "full_day", "hours_worked": 8.0},
    )
    res = auth_client.post(
        f"/payroll/approve?cooperative_id={test_cooperative.id}",
        json={"period_start": "2026-09-01", "period_end": "2026-09-30"},
    )
    assert res.status_code == 201
    payouts = res.json()
    assert len(payouts) >= 1
    assert payouts[0]["status"] == "approved"


def test_payroll_history(auth_client, test_cooperative):
    worker = auth_client.post(
        f"/workers/?cooperative_id={test_cooperative.id}",
        json={"name": "History", "phone": "0241112252", "wage_rate": 40.0},
    ).json()
    auth_client.post(
        f"/attendance/?cooperative_id={test_cooperative.id}",
        json={"worker_id": worker["id"], "date": "2026-09-01", "shift": "afternoon", "hours_worked": 4.0},
    )
    auth_client.post(
        f"/payroll/approve?cooperative_id={test_cooperative.id}",
        json={"period_start": "2026-09-01", "period_end": "2026-09-30"},
    )
    res = auth_client.get(f"/payroll/history?cooperative_id={test_cooperative.id}")
    assert res.status_code == 200
    assert len(res.json()) >= 1


def test_payroll_duplicate_approve(auth_client, test_cooperative):
    worker = auth_client.post(
        f"/workers/?cooperative_id={test_cooperative.id}",
        json={"name": "Duplicate", "phone": "0241112253", "wage_rate": 35.0},
    ).json()
    auth_client.post(
        f"/attendance/?cooperative_id={test_cooperative.id}",
        json={"worker_id": worker["id"], "date": "2026-09-01", "shift": "morning"},
    )
    auth_client.post(
        f"/payroll/approve?cooperative_id={test_cooperative.id}",
        json={"period_start": "2026-09-01", "period_end": "2026-09-30"},
    )
    res = auth_client.post(
        f"/payroll/approve?cooperative_id={test_cooperative.id}",
        json={"period_start": "2026-09-01", "period_end": "2026-09-30"},
    )
    assert res.status_code == 409


def test_disburse_payroll_uses_stable_external_ref(auth_client, test_cooperative, monkeypatch):
    worker = auth_client.post(
        f"/workers/?cooperative_id={test_cooperative.id}",
        json={"name": "Disburse Me", "phone": "0241112254", "wage_rate": 50.0, "pay_type": "hourly"},
    ).json()
    auth_client.post(
        f"/attendance/?cooperative_id={test_cooperative.id}",
        json={"worker_id": worker["id"], "date": "2026-09-01", "shift": "full_day", "hours_worked": 8.0},
    )
    approved = auth_client.post(
        f"/payroll/approve?cooperative_id={test_cooperative.id}",
        json={"period_start": "2026-09-01", "period_end": "2026-09-30"},
    ).json()
    payout_id = approved[0]["id"]
    seen_refs = []

    async def fake_transfer(self, *, receiver_phone, amount, reference, external_ref=None, **kwargs):
        seen_refs.append(external_ref)
        return {
            "success": True,
            "provider_transfer_ref": external_ref,
            "external_ref": external_ref,
            "message": "ok",
            "raw": {},
        }

    async def fake_sms(self, *args, **kwargs):
        return {"success": True}

    monkeypatch.setattr(
        "app.services.providers.moolre_adapter.MoolrePaymentAdapter.initiate_transfer",
        fake_transfer,
    )

    async def fake_status(self, reference, **kwargs):
        return {"status": "completed", "amount": "400.00"}

    monkeypatch.setattr(
        "app.services.providers.moolre_adapter.MoolrePaymentAdapter.transfer_status",
        fake_status,
    )
    monkeypatch.setattr(
        "app.services.providers.moolre_adapter.MoolreSmsAdapter.send_sms",
        fake_sms,
    )

    res = auth_client.post(
        f"/payroll/disburse?cooperative_id={test_cooperative.id}",
        json={"period_start": "2026-09-01", "period_end": "2026-09-30"},
    )
    assert res.status_code == 200
    payouts = res.json()
    assert payouts[0]["status"] == "paid"
    assert payouts[0]["id"] == payout_id
    assert seen_refs == [payouts[0]["provider_payment_ref"]]
    # Some providers turn non-numeric references into 0.
    assert seen_refs[0].isdigit() and len(seen_refs[0]) == 12


def test_payroll_excludes_cross_tenant_attendance(
    auth_client, test_cooperative, another_cooperative, db
):
    from datetime import date

    from app.models.worker import Worker
    from app.models.worker_attendance import Shift, WorkerAttendance

    foreign_worker = Worker(
        cooperative_id=another_cooperative.id,
        name="Foreign Payroll",
        phone="0241112286",
        wage_rate=100,
    )
    db.add(foreign_worker)
    db.flush()
    db.add(
        WorkerAttendance(
            cooperative_id=test_cooperative.id,
            worker_id=foreign_worker.id,
            date=date(2026, 10, 1),
            shift=Shift.full_day,
            hours_worked=8,
        )
    )
    db.commit()

    res = auth_client.get(
        f"/payroll/summary?cooperative_id={test_cooperative.id}"
        "&period_start=2026-10-01&period_end=2026-10-31"
    )

    assert res.status_code == 200
    assert res.json()["total_workers"] == 0
    assert res.json()["total_gross"] == 0


def test_payroll_blocked_without_payroll_feature(auth_client, db):
    from app.models.models import Cooperative

    coop = Cooperative(
        name="Starter Payroll",
        currency="GHS",
        organization_type="solo_farm",
        subscription_plan="starter",
    )
    db.add(coop)
    db.commit()
    res = auth_client.get(
        f"/payroll/summary?cooperative_id={coop.id}&period_start=2026-09-01&period_end=2026-09-30"
    )
    assert res.status_code == 403
    assert res.json()["detail"]["code"] == "feature_not_in_plan"
    assert res.json()["detail"]["feature"] == "payroll"


PERIOD = {"period_start": "2026-09-01", "period_end": "2026-09-30"}


class FakeProvider:
    """Records transfers; replies are set per test."""

    def __init__(self):
        self.sent = []
        self.transfer = {"success": True}
        self.status = {"status": "completed", "amount": "400.00"}
        self.during_transfer = None

    async def initiate_transfer(self, **kwargs):
        self.sent.append(kwargs["external_ref"])
        if self.during_transfer:
            await self.during_transfer()
        if isinstance(self.transfer, Exception):
            raise self.transfer
        return self.transfer

    async def transfer_status(self, reference, id_type):
        assert (reference, id_type) == (self.sent[-1], "1")
        return self.status


@pytest.fixture()
def provider(monkeypatch):
    fake = FakeProvider()
    monkeypatch.setattr(payroll_service, "get_payment_provider", lambda: fake)
    return fake


@pytest.fixture()
def sms(monkeypatch):
    sent = []

    async def send(self, recipient, message, **kwargs):
        sent.append(recipient)
        return {"success": True}

    monkeypatch.setattr(CommunicationsService, "send_single_sms", send)
    return sent


@pytest.fixture()
def approved(auth_client, test_cooperative):
    worker = auth_client.post(
        f"/workers/?cooperative_id={test_cooperative.id}",
        json={
            "name": "Paid Once",
            "phone": "0241112277",
            "wage_rate": 50.0,
            "pay_type": "hourly",
        },
    ).json()
    auth_client.post(
        f"/attendance/?cooperative_id={test_cooperative.id}",
        json={
            "worker_id": worker["id"],
            "date": "2026-09-01",
            "shift": "full_day",
            "hours_worked": 8.0,
        },
    )
    response = _post(auth_client, test_cooperative, "approve")
    assert response.status_code == 201, response.text
    return response.json()[0]


def _post(client, cooperative, action, period=PERIOD):
    return client.post(
        f"/payroll/{action}?cooperative_id={cooperative.id}", json=period
    )


def test_second_disburse_during_transfer_does_not_send_again(
    db, test_cooperative, approved, provider, sms
):
    async def disburse():
        return await payroll_service.disburse_period(
            db,
            cooperative_id=test_cooperative.id,
            period_start=date(2026, 9, 1),
            period_end=date(2026, 9, 30),
        )

    nested = []

    async def second_request():
        nested.append(await disburse())

    provider.during_transfer = second_request
    first = asyncio.run(disburse())

    assert nested == [[]]
    assert first[0].id == approved["id"]
    assert provider.sent == [first[0].provider_payment_ref]
    assert first[0].status == PayoutStatus.paid
    assert sms == ["0241112277"]


@pytest.mark.parametrize(
    "reply",
    [{"success": False, "outcome_unknown": True}, RuntimeError("connection lost")],
)
def test_unknown_outcome_stays_processing_until_confirmed(
    auth_client, test_cooperative, approved, provider, sms, reply
):
    provider.transfer = reply
    provider.status = {"status": "pending"}

    payout = _post(auth_client, test_cooperative, "disburse").json()[0]
    assert payout["status"] == "processing"
    assert "already have been paid" in payout["failure_reason"]
    assert sms == []
    # Nothing is left to send, however often it is pressed.
    assert _post(auth_client, test_cooperative, "disburse").status_code == 404

    provider.status = {"status": "completed", "amount": "400.00"}
    payout = _post(auth_client, test_cooperative, "reconcile").json()[0]
    assert payout["status"] == "paid"
    assert payout["failure_reason"] is None
    assert len(provider.sent) == 1
    assert len(sms) == 1
    assert _post(auth_client, test_cooperative, "reconcile").json() == []


def test_rejected_transfer_is_failed(
    auth_client, test_cooperative, approved, provider, sms
):
    provider.transfer = {"success": False, "message": "Insufficient balance"}
    payout = _post(auth_client, test_cooperative, "disburse").json()[0]
    assert (payout["status"], payout["failure_reason"]) == (
        "failed",
        "Insufficient balance",
    )
    assert sms == []


@pytest.mark.parametrize("amount", ["40.00", None])
def test_amount_mismatch_is_not_marked_paid(
    auth_client, test_cooperative, approved, provider, sms, amount
):
    provider.status = {"status": "completed", "amount": amount}
    payout = _post(auth_client, test_cooperative, "disburse").json()[0]
    assert payout["status"] == "processing"
    assert "expected GHS 400.00" in payout["failure_reason"]


def test_overlapping_period_cannot_be_approved(
    auth_client, test_cooperative, approved
):
    overlap = {"period_start": "2026-09-30", "period_end": "2026-10-15"}
    response = _post(auth_client, test_cooperative, "approve", overlap)
    assert response.status_code == 409
    assert "2026-09-01 to 2026-09-30" in response.json()["detail"]

    following = {"period_start": "2026-10-01", "period_end": "2026-10-15"}
    response = _post(auth_client, test_cooperative, "approve", following)
    assert response.status_code == 201


def test_retry_sends_failed_payout_under_a_new_reference(
    auth_client, test_cooperative, approved, provider, sms, monkeypatch, db
):
    provider.transfer = {"success": False, "message": "Insufficient balance"}
    failed = _post(auth_client, test_cooperative, "disburse").json()[0]
    assert failed["status"] == "failed"

    async def status(reference, id_type):
        if reference == failed["provider_payment_ref"]:
            return {"status": "failed", "answered": True}
        return {"status": "completed", "amount": "400.00"}

    monkeypatch.setattr(provider, "transfer_status", status)
    provider.transfer = {"success": True}
    payout = _post(auth_client, test_cooperative, "retry").json()[0]
    assert payout["status"] == "paid"
    assert payout["failure_reason"] is None
    assert provider.sent == [
        failed["provider_payment_ref"],
        payout["provider_payment_ref"],
    ]
    assert provider.sent[0] != provider.sent[1]
    entry = db.query(AdminAuditLog).filter_by(action="wage_payout.retried").one()
    assert failed["provider_payment_ref"] in entry.details
    # A paid payout is not failed any more.
    assert _post(auth_client, test_cooperative, "retry").status_code == 404


@pytest.mark.parametrize(
    ("answer", "status"),
    [
        ({"status": "completed", "amount": "400.00", "answered": True}, "paid"),
        ({"status": "completed", "amount": "40.00", "answered": True}, "processing"),
        ({"status": "pending", "answered": True, "in_progress": True}, "processing"),
        ({"status": "pending", "answered": False}, "failed"),
    ],
)
def test_retry_never_resends_when_the_first_transfer_may_have_worked(
    auth_client, test_cooperative, approved, provider, sms, answer, status
):
    provider.transfer = {"success": False, "message": "Rejected"}
    _post(auth_client, test_cooperative, "disburse")
    provider.transfer = {"success": True}
    provider.status = answer
    payout = _post(auth_client, test_cooperative, "retry").json()[0]
    assert payout["status"] == status
    assert len(provider.sent) == 1


def test_concurrent_retries_send_once(db, test_cooperative, approved, provider, sms, auth_client):
    provider.transfer = {"success": False, "message": "Rejected"}
    failed = _post(auth_client, test_cooperative, "disburse").json()[0]
    first, phone = payroll_service._claim(
        db, failed["id"], retry_of=failed["provider_payment_ref"], actor="1"
    )
    assert phone
    assert first.provider_payment_ref != failed["provider_payment_ref"]
    # The second request checked the same old reference before the first claimed.
    _, phone = payroll_service._claim(
        db, failed["id"], retry_of=failed["provider_payment_ref"], actor="2"
    )
    assert phone is None


@pytest.fixture()
def stuck(auth_client, test_cooperative, approved, provider, sms):
    provider.status = {"status": "pending", "answered": True}
    payout = _post(auth_client, test_cooperative, "disburse").json()[0]
    assert payout["status"] == "processing"
    return payout


def _resolve(client, cooperative, payout, outcome, reason="Confirmed with the bank"):
    return client.post(
        f"/payroll/payouts/{payout['id']}/resolve?cooperative_id={cooperative.id}",
        json={"outcome": outcome, "reason": reason},
    )


@pytest.mark.parametrize("outcome", ["paid", "failed"])
def test_stuck_payout_can_be_resolved_by_hand(
    auth_client, test_cooperative, stuck, db, outcome
):
    response = _resolve(auth_client, test_cooperative, stuck, outcome)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == outcome
    assert (response.json()["paid_at"] is not None) == (outcome == "paid")
    entry = db.query(AdminAuditLog).filter_by(action=f"wage_payout.marked_{outcome}").one()
    assert "Confirmed with the bank" in entry.details
    assert entry.resource_id == str(stuck["id"])
    assert _resolve(auth_client, test_cooperative, stuck, outcome).status_code == 409


@pytest.mark.parametrize(
    ("outcome", "answer"),
    [
        ("paid", {"status": "failed", "answered": True}),
        ("failed", {"status": "completed", "amount": "400.00", "answered": True}),
        ("failed", {"status": "completed", "amount": "40.00", "answered": True}),
        ("failed", {"status": "pending", "answered": True, "in_progress": True}),
        ("paid", {"status": "pending", "answered": False}),
        ("failed", {"status": "pending", "answered": False}),
    ],
)
def test_manual_resolution_refused_against_the_provider(
    auth_client, test_cooperative, stuck, provider, db, outcome, answer
):
    provider.status = answer
    response = _resolve(auth_client, test_cooperative, stuck, outcome)
    assert response.status_code == 409, response.text
    assert db.query(AdminAuditLog).count() == 0


def test_manual_resolution_needs_a_reason_and_the_right_farm(
    auth_client, test_cooperative, another_cooperative, stuck
):
    assert _resolve(auth_client, test_cooperative, stuck, "paid", "   ").status_code == 422
    assert _resolve(auth_client, another_cooperative, stuck, "paid").status_code == 404


def test_approved_wages_can_be_paid_after_the_plan_lapses(
    auth_client, test_cooperative, approved, provider, sms, db
):
    test_cooperative.subscription_plan = "starter"
    test_cooperative.subscription_status = "expired"
    db.commit()
    assert _post(auth_client, test_cooperative, "approve").status_code == 403
    paid = _post(auth_client, test_cooperative, "disburse")
    assert paid.status_code == 200, paid.text
    assert paid.json()[0]["status"] == "paid"
    assert _post(auth_client, test_cooperative, "reconcile").status_code == 200
    history = auth_client.get(f"/payroll/history?cooperative_id={test_cooperative.id}")
    assert history.status_code == 200
