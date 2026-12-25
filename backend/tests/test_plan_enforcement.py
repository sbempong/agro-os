"""Plan gates on writes, activation caps, SMS quota, and duplicate answers."""

import asyncio
from datetime import datetime, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import IntegrityError

from app.config import get_settings
from app.models.models import (
    CommunicationLog,
    Cooperative,
    CooperativeMembership,
    Farmer,
    MembershipStatus,
    User,
)
from app.models.worker import Worker, WorkerStatus
from app.services import entitlements, ussd_codes
from app.services import subscription_lifecycle as lifecycle
from app.services.auth_service import create_access_token, get_password_hash
from app.services.communications_service import CommunicationsService


@pytest.fixture()
def auth_enabled(monkeypatch):
    monkeypatch.setenv("AUTH_ENABLED", "true")
    monkeypatch.setenv("SECRET_KEY", "strong-plan-enforcement-test-secret")
    monkeypatch.setenv("ADMIN_PASSWORD", "strong-plan-enforcement-password")
    get_settings.cache_clear()


def _workspace(db, plan="starter", organization_type="cooperative", **values):
    workspace = Cooperative(
        name=f"{plan} {organization_type}",
        currency="GHS",
        organization_type=organization_type,
        subscription_plan=plan,
        subscription_status="active",
        subscription_expires_at=(
            None if plan == "starter" else datetime.utcnow() + timedelta(days=30)
        ),
        **values,
    )
    db.add(workspace)
    db.commit()
    return workspace


def _headers(db, workspace, role="admin"):
    user = User(
        email=f"{role}-{workspace.id}@example.com",
        hashed_password=get_password_hash("x" * 12),
        role=role,
        cooperative_id=workspace.id,
    )
    db.add(user)
    db.commit()
    return {"Authorization": f"Bearer {create_access_token({'sub': user.email})}"}


def _members(db, workspace, count, **values):
    memberships = []
    for index in range(count):
        farmer = Farmer(name=f"Member {index}", phone=f"+23320{workspace.id:03d}{index:04d}")
        db.add(farmer)
        db.flush()
        membership = CooperativeMembership(
            farmer_id=farmer.id, cooperative_id=workspace.id, **values
        )
        db.add(membership)
        memberships.append(membership)
    db.commit()
    return memberships


# --- B1: changes are gated, reads and approved money are not ---------------

COMMERCE_WRITES = [
    ("post", "/intakes/"),
    ("post", "/intakes/1/accept"),
    ("post", "/aggregation-batches/"),
    ("post", "/buyers/"),
    ("patch", "/buyers/1"),
    ("post", "/sales/"),
    ("post", "/settlements/sales/1/calculate"),
]
COMMERCE_READS = [
    "/intakes/",
    "/aggregation-batches/",
    "/buyers/",
    "/sales/",
    "/settlements/",
    "/reports/buyers.csv",
]


def _is_gated(response, feature):
    detail = response.json().get("detail")
    return (
        response.status_code == 403
        and isinstance(detail, dict)
        and (detail["code"], detail["feature"]) == ("feature_not_in_plan", feature)
    )


def test_lapsed_cooperative_keeps_reads_but_not_commerce_writes(
    client, db, auth_enabled
):
    workspace = _workspace(db, "growth")
    headers = _headers(db, workspace)
    allowed = client.post("/buyers/", headers=headers, json={"name": "Buyer"})
    assert allowed.status_code == 201, allowed.text

    workspace.subscription_expires_at = datetime.utcnow() - timedelta(days=60)
    db.commit()
    for method, path in COMMERCE_WRITES:
        response = client.request(method, path, headers=headers, json={})
        assert _is_gated(response, "commerce"), (path, response.text)
    for path in COMMERCE_READS:
        response = client.get(path, headers=headers)
        assert response.status_code == 200, (path, response.text)
    assert client.get("/buyers/", headers=headers).json()[0]["name"] == "Buyer"


@pytest.mark.parametrize("action", ["submit", "approve", "disburse", "retry-failed", "reconcile"])
def test_approved_settlements_can_be_paid_on_any_plan(client, db, auth_enabled, action):
    headers = _headers(db, _workspace(db))
    response = client.post(f"/settlements/999/{action}", headers=headers)
    assert response.status_code == 404, response.text  # past the plan gate


def test_lapsed_solo_farm_keeps_reads_but_not_writes(client, db, auth_enabled):
    farm = _workspace(db, "solo", "solo_farm")
    headers = _headers(db, farm)
    scope = f"?cooperative_id={farm.id}"
    task = {"title": "Weed", "task_type": "general", "scheduled_date": "2026-08-01"}
    worker = client.post(
        f"/workers/{scope}", headers=headers, json={"name": "Ama", "phone": "024"}
    )
    assert worker.status_code == 201, worker.text
    assert client.post(f"/tasks/{scope}", headers=headers, json=task).status_code == 201

    farm.subscription_expires_at = datetime.utcnow() - timedelta(days=60)
    db.commit()
    worker_path = f"/workers/{worker.json()['id']}{scope}"
    for method, path, feature in [
        ("post", f"/workers/{scope}", "workers"),
        ("patch", worker_path, "workers"),
        ("post", f"/tasks/{scope}", "tasks"),
        ("patch", f"/tasks/1{scope}", "tasks"),
        ("post", f"/attendance/{scope}", "attendance"),
        ("post", f"/production/farm/{scope}", "farm_production"),
    ]:
        response = client.request(method, path, headers=headers, json={})
        assert _is_gated(response, feature), (path, response.text)
    for path in ("/workers/", "/tasks/", "/attendance/", "/production/farm/"):
        assert client.get(f"{path}{scope}", headers=headers).status_code == 200, path
    # Reducing usage is never blocked.
    assert client.delete(worker_path, headers=headers).status_code == 204


def test_write_gate_is_off_without_auth(client, cooperative):
    response = client.post(
        "/buyers/", json={"cooperative_id": cooperative["id"], "name": "Open"}
    )
    assert response.status_code == 201, response.text


# --- B2: a trial follows the organisation's track --------------------------


def test_solo_farm_signup_trial_can_add_a_worker(client, db):
    signup = client.post(
        "/auth/signup",
        json={
            "email": "solo-trial@example.com",
            "password": "strong-password",
            "cooperative_name": "Solo Trial",
            "organization_type": "solo_farm",
        },
    )
    assert signup.status_code == 201, signup.text
    farm_id = signup.json()["cooperative_id"]
    usage = client.get(f"/cooperatives/{farm_id}/usage").json()
    assert (usage["status"], usage["effective_plan_key"]) == ("trial", "solo")
    assert usage["limits"]["workers"]["limit"] == 20
    created = client.post(
        f"/workers/?cooperative_id={farm_id}", json={"name": "Ama", "phone": "0241110001"}
    )
    assert created.status_code == 201, created.text


def test_solo_trial_ends_on_the_free_tier():
    farm = Cooperative(name="Farm", organization_type="solo_farm")
    lifecycle.start_trial(farm)
    after = datetime.utcnow() + timedelta(days=lifecycle.TRIAL_DAYS + 1)
    assert lifecycle.effective_plan_key(farm) == "solo"
    assert lifecycle.effective_plan_key(farm, after) == "starter"


# --- B3: becoming active counts against the cap ----------------------------


def test_reactivating_a_member_respects_the_cap(client, db):
    workspace = _workspace(db)
    _members(db, workspace, 10)
    inactive = CooperativeMembership(
        farmer=Farmer(name="Returning", phone="+233209999999"),
        cooperative_id=workspace.id,
        membership_status=MembershipStatus.inactive,
    )
    db.add(inactive)
    db.commit()
    url = f"/farmers/{inactive.id}"
    blocked = client.put(url, json={"membership_status": "active"})
    assert blocked.status_code == 403, blocked.text
    assert blocked.json()["detail"]["code"] == "plan_limit_reached"
    db.refresh(inactive)
    assert inactive.membership_status == MembershipStatus.inactive

    active = db.query(CooperativeMembership).filter_by(
        cooperative_id=workspace.id, membership_status=MembershipStatus.active
    )
    # At the cap, an already active member can still be edited.
    same = client.put(
        f"/farmers/{active.first().id}",
        json={"membership_status": "active", "location": "Ho"},
    )
    assert same.status_code == 200, same.text
    active.first().membership_status = MembershipStatus.inactive
    db.commit()
    assert client.put(url, json={"membership_status": "active"}).status_code == 200


def test_reactivating_a_worker_respects_the_cap(client, db, test_cooperative):
    farm = test_cooperative
    db.add_all(
        Worker(cooperative_id=farm.id, name=f"W{i}", phone=f"02400000{i:02d}")
        for i in range(20)
    )
    former = Worker(
        cooperative_id=farm.id,
        name="Former",
        phone="0249999999",
        status=WorkerStatus.inactive,
    )
    db.add(former)
    db.commit()
    url = f"/workers/{former.id}?cooperative_id={farm.id}"
    blocked = client.patch(url, json={"status": "active"})
    assert blocked.status_code == 403, blocked.text
    assert blocked.json()["detail"]["code"] == "plan_limit_reached"
    assert client.patch(url, json={"name": "Renamed"}).status_code == 200

    db.query(Worker).filter_by(phone="0240000000").one().status = WorkerStatus.inactive
    db.commit()
    assert client.patch(url, json={"status": "active"}).status_code == 200


# --- B4, B5: SMS quota -----------------------------------------------------


@pytest.fixture()
def sms(monkeypatch):
    provider = AsyncMock()
    accepted = {"success": True, "message": "queued", "raw": {}}
    provider.send_sms.return_value = accepted
    provider.send_bulk_sms.return_value = accepted
    monkeypatch.setattr(
        "app.services.communications_service._default_sms_provider", lambda: provider
    )
    return provider


def _used(db, workspace, value=None):
    if value is not None:
        workspace.sms_sent_this_month = value
        workspace.sms_month_reset = datetime.utcnow()
        db.commit()
    db.refresh(workspace)
    return workspace.sms_sent_this_month


BULK = {
    "broadcast": {"message": "Hello"},
    "dues-reminder": {"amount": 20, "due_date": "30 June"},
}


@pytest.mark.parametrize("kind", BULK)
def test_bulk_sms_counts_consenting_members_only(client, db, sms, kind):
    workspace = _workspace(db)
    _members(db, workspace, 2, sms_consent=True)
    farmer = Farmer(name="Opted out", phone="+233208888888")
    db.add(farmer)
    db.flush()
    db.add(CooperativeMembership(farmer_id=farmer.id, cooperative_id=workspace.id))
    db.commit()
    body = {"cooperative_id": workspace.id, **BULK[kind]}

    _used(db, workspace, 98)  # Two messages left for three members.
    sent = client.post(f"/communications/sms/{kind}", json=body)
    assert sent.status_code == 200, sent.text
    assert _used(db, workspace) == 100

    blocked = client.post(f"/communications/sms/{kind}", json=body)
    assert blocked.status_code == 403
    assert blocked.json()["detail"]["code"] == "sms_quota_exceeded"
    assert sms.send_bulk_sms.await_count == 1


@pytest.mark.parametrize(("unknown", "used"), [(False, 0), (True, 2)])
def test_quota_is_given_back_only_when_sms_was_refused(client, db, sms, unknown, used):
    workspace = _workspace(db)
    _members(db, workspace, 2, sms_consent=True)
    sms.send_bulk_sms.return_value = {
        "success": False,
        "message": "No",
        "outcome_unknown": unknown,
    }
    response = client.post(
        "/communications/sms/broadcast",
        json={"cooperative_id": workspace.id, "message": "Hello"},
    )
    assert response.status_code == 502
    assert _used(db, workspace) == used


def _announce(client, workspace, send_sms=True):
    return client.post(
        f"/announcements/?cooperative_id={workspace.id}",
        json={"title": "Meeting", "body": "Ten o'clock", "send_sms": send_sms},
    )


def test_announcement_sms_uses_the_quota(client, db, sms):
    workspace = _workspace(db)
    _members(db, workspace, 2, sms_consent=True)
    sms.send_sms.side_effect = [
        {"success": True, "message": "queued", "raw": {}},
        {"success": False, "message": "Bad number", "raw": {}},
    ]
    response = _announce(client, workspace)
    assert response.status_code == 201, response.text
    assert response.json()["sms_sent"] == 1
    assert response.json()["send_sms"] is True
    assert _used(db, workspace) == 1


def test_announcement_over_quota_is_posted_without_sms(client, db, sms):
    workspace = _workspace(db)
    _members(db, workspace, 2, sms_consent=True)
    _used(db, workspace, 99)
    response = _announce(client, workspace)
    assert response.status_code == 201, response.text
    assert response.json()["sms_sent"] == 0
    assert "SMS quota of 100" in response.json()["sms_message"]
    sms.send_sms.assert_not_awaited()
    assert _used(db, workspace) == 99
    listed = client.get(f"/announcements/?cooperative_id={workspace.id}").json()
    assert [(row["title"], row["send_sms"]) for row in listed] == [("Meeting", False)]
    log = db.query(CommunicationLog).filter_by(cooperative_id=workspace.id).one()
    assert (log.status, log.recipients_count) == ("skipped_no_quota", 0)


@pytest.mark.parametrize("problem", ["quota", "provider"])
def test_task_is_created_when_sms_cannot_be_sent(
    client, db, sms, test_cooperative, problem
):
    farm = test_cooperative
    worker = Worker(cooperative_id=farm.id, name="Ama", phone="0240000001")
    db.add(worker)
    db.commit()
    _used(db, farm, 200 if problem == "quota" else 0)
    if problem == "provider":
        sms.send_sms.side_effect = RuntimeError("connection lost")
    task = {
        "title": "Weed",
        "task_type": "general",
        "scheduled_date": "2026-08-01",
        "worker_ids": [worker.id],
    }
    response = client.post(f"/tasks/?cooperative_id={farm.id}", json=task)
    assert response.status_code == 201, response.text
    assert sms.send_sms.await_count == (0 if problem == "quota" else 1)
    assert _used(db, farm) == (200 if problem == "quota" else 1)


def test_payment_sms_ignores_the_quota(db, sms):
    workspace = _workspace(db)
    (member,) = _members(db, workspace, 1, sms_consent=True)
    _used(db, workspace, 100)
    service = CommunicationsService()
    result = asyncio.run(
        service.send_payment_confirmation(member, 20, "ref", db)
    )
    assert result["success"]
    result = asyncio.run(
        service.send_payment_action_required(member, 20, "ref", db)
    )
    assert result["success"]
    assert _used(db, workspace) == 100


# --- B6: USSD joining codes ------------------------------------------------


def test_organization_cooperative_gets_a_ussd_code(client, db, auth_enabled):
    workspace = _workspace(db)
    headers = _headers(db, workspace)
    organization = client.post("/organizations", headers=headers, json={"name": "Union"})
    created = client.post(
        f"/organizations/{organization.json()['id']}/cooperatives",
        headers=headers,
        json={"name": "Branch"},
    )
    assert created.status_code == 201, created.text
    assert db.get(Cooperative, created.json()["id"]).ussd_code in ussd_codes.ALL_CODES


def test_ussd_code_is_picked_again_when_another_request_takes_it(db, monkeypatch):
    taken = _workspace(db, ussd_code="4321")
    picks = iter([taken.ussd_code, "4322"])
    monkeypatch.setattr(ussd_codes.secrets, "choice", lambda _free: next(picks))
    late = _workspace(db)
    assert ussd_codes.assign_ussd_code(db, late) == "4322"
    db.commit()
    assert db.get(Cooperative, late.id).ussd_code == "4322"


def test_running_out_of_ussd_codes_does_not_hang(db, monkeypatch):
    _workspace(db, ussd_code="4321")
    monkeypatch.setattr(ussd_codes, "ALL_CODES", frozenset({"4321"}))
    late = _workspace(db)
    assert ussd_codes.assign_ussd_code(db, late) is None
    assert late.id is not None


def test_backfill_gives_codes_only_where_missing(db):
    path = Path(__file__).parents[1] / "scripts/backfill_ussd_codes.py"
    spec = spec_from_file_location("backfill_ussd_codes", path)
    script = module_from_spec(spec)
    spec.loader.exec_module(script)

    kept = _workspace(db, ussd_code="4321")
    missing = _workspace(db)
    found, assigned = script.backfill(db, dry_run=True)
    assert found >= 1 and assigned == 0
    assert missing.ussd_code is None
    assert script.backfill(db) == (found, found)
    assert missing.ussd_code and kept.ussd_code == "4321"
    assert script.backfill(db) == (0, 0)


# --- B7: duplicates answer 409 ---------------------------------------------


def test_duplicate_names_and_codes_answer_409(client, cooperative):
    scope = {"cooperative_id": cooperative["id"]}
    buyer = {**scope, "name": "Accra Foods"}
    assert client.post("/buyers/", json=buyer).status_code == 201
    repeated = client.post("/buyers/", json=buyer)
    assert repeated.status_code == 409
    assert repeated.json()["detail"] == "A buyer with this name already exists"

    other = client.post("/buyers/", json={**scope, "name": "Tema Foods"}).json()
    renamed = client.patch(
        f"/buyers/{other['id']}?cooperative_id={cooperative['id']}",
        json={"name": "Accra Foods"},
    )
    assert renamed.status_code == 409

    batch = {**scope, "code": "B-1", "crop_type": "Maize"}
    assert client.post("/aggregation-batches/", json=batch).status_code == 201
    repeated = client.post("/aggregation-batches/", json=batch)
    assert repeated.status_code == 409
    assert "code already exists" in repeated.json()["detail"]


def test_worker_cannot_take_another_workers_phone(client, test_cooperative):
    url = f"?cooperative_id={test_cooperative.id}"
    for name, phone in (("Ama", "0240000001"), ("Esi", "0240000002")):
        worker = client.post(f"/workers/{url}", json={"name": name, "phone": phone})
        assert worker.status_code == 201
    response = client.patch(
        f"/workers/{worker.json()['id']}{url}", json={"phone": "0240000001"}
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "Worker with this phone already exists"


def test_unhandled_integrity_error_answers_409_without_sql(client, monkeypatch):
    def boom(*_args, **_kwargs):
        raise IntegrityError("INSERT INTO secrets", {}, Exception("secret detail"))

    monkeypatch.setattr(entitlements, "usage_summary", boom)
    created = client.post("/cooperatives/", json={"name": "Clash"}).json()
    response = client.get(f"/cooperatives/{created['id']}/usage")
    assert response.status_code == 409
    assert "secret" not in response.text and "INSERT" not in response.text


def test_meetings_need_a_plan_with_members(client, db, auth_enabled):
    # Every cooperative plan keeps a member register, also after a paid plan lapses.
    cooperative = _workspace(db, "growth")
    headers = _headers(db, cooperative)
    cooperative.subscription_expires_at = datetime.utcnow() - timedelta(days=60)
    member = _members(db, cooperative, 1)[0]
    meeting = {
        "event_name": "AGM",
        "event_date": "2026-09-20",
        "records": [{"farmer_id": member.id, "attended": True}],
    }
    response = client.post("/meetings/attendance", headers=headers, json=meeting)
    assert response.status_code == 201, response.text

    farm_headers = _headers(db, _workspace(db, "solo", "solo_farm"))
    response = client.post("/meetings/attendance", headers=farm_headers, json=meeting)
    assert _is_gated(response, "members"), response.text
    assert client.get("/meetings/attendance", headers=farm_headers).status_code == 200


def test_dashboard_loans_need_the_loans_feature(client, db, auth_enabled):
    starter = _headers(db, _workspace(db))
    assert _is_gated(client.get("/dashboard/loans", headers=starter), "loans")
    growth = _headers(db, _workspace(db, "growth"))
    assert client.get("/dashboard/loans", headers=growth).status_code == 200
