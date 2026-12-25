"""One tenant (or an anonymous caller) must not read or redirect another's money."""

from datetime import date

import pytest

from app.config import get_settings
from app.models.models import Cooperative, CooperativeMembership, Farmer, User
from app.models.wage_payout import PayoutStatus, WagePayout
from app.models.worker import Worker
from app.services.auth_service import create_access_token
from app.services.ussd_application import LINK_SHARED_MSG

OLD_PHONE = "0241111111"
NEW_PHONE = "0249999999"
LINK_OPTION = "7"


@pytest.fixture()
def auth_enabled(monkeypatch):
    monkeypatch.setenv("AUTH_ENABLED", "true")
    monkeypatch.setenv("SECRET_KEY", "test-exposure-secret-key-long-enough")
    monkeypatch.setenv("ADMIN_PASSWORD", "test-exposure-admin-password")
    monkeypatch.setenv("USSD_CALLBACK_SECRET", "gateway-secret")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _cooperative(db, name, code):
    cooperative = Cooperative(
        name=name, currency="GHS", ussd_code=code, wallet_account_id=f"WALLET-{name}"
    )
    db.add(cooperative)
    db.commit()
    return cooperative


def _headers(db, cooperative):
    user = User(
        email=f"admin-{cooperative.id}@example.com",
        hashed_password="unused",
        role="admin",
        cooperative_id=cooperative.id,
    )
    db.add(user)
    db.commit()
    return {"Authorization": f"Bearer {create_access_token({'sub': user.email})}"}


def _join(db, farmer, cooperative, code):
    membership = CooperativeMembership(
        farmer_id=farmer.id, cooperative_id=cooperative.id, farmer_code=code
    )
    db.add(membership)
    db.commit()
    return membership


@pytest.fixture()
def farmer(db):
    farmer = Farmer(name="Ama Shared", phone=OLD_PHONE, location="Kumasi")
    db.add(farmer)
    db.commit()
    return farmer


@pytest.fixture()
def coop_a(db):
    return _cooperative(db, "A", "1111")


@pytest.fixture()
def coop_b(db):
    return _cooperative(db, "B", "2222")


# --- Worker pay over USSD ---------------------------------------------------


@pytest.fixture()
def paid_worker(db, coop_a):
    worker = Worker(
        cooperative_id=coop_a.id, name="Yaw", phone="0241234567", wage_rate=50
    )
    db.add(worker)
    db.flush()
    db.add(
        WagePayout(
            cooperative_id=coop_a.id,
            worker_id=worker.id,
            period_start=date(2026, 1, 1),
            period_end=date(2026, 1, 31),
            total_hours=8,
            total_shifts=1,
            wage_rate=50,
            gross_amount=400,
            status=PayoutStatus.paid,
        )
    )
    db.commit()
    return worker


@pytest.mark.parametrize("query", ["", "?secret=wrong"])
def test_worker_pay_needs_the_gateway_secret(client, auth_enabled, paid_worker, query):
    body = {"session_id": "s", "phone": paid_worker.phone, "text": "2"}
    response = client.post(f"/ussd/worker/menu{query}", json=body)
    assert response.status_code == 401
    assert "400" not in response.text


def test_worker_menu_works_for_the_gateway(client, auth_enabled, paid_worker):
    body = {"session_id": "s", "phone": paid_worker.phone, "text": "2"}
    response = client.post("/ussd/worker/menu?secret=gateway-secret", json=body)
    assert response.status_code == 200
    assert "GHS 400.00" in response.json()["response"]


# --- Farmers shared between cooperatives ------------------------------------


@pytest.mark.parametrize(
    "change",
    [
        {"phone": NEW_PHONE},
        {"name": "Someone Else"},
        {"email": "other@example.com"},
        {"location": "Tamale"},
    ],
)
def test_admin_cannot_change_identity_another_cooperative_uses(
    client, db, auth_enabled, farmer, coop_a, coop_b, change
):
    membership = _join(db, farmer, coop_a, "100001")
    _join(db, farmer, coop_b, "100002")
    response = client.put(
        f"/farmers/{membership.id}",
        json={**change, "crop_type": "Maize"},
        headers=_headers(db, coop_a),
    )
    assert response.status_code == 409
    db.expire_all()
    assert (farmer.phone, farmer.name, farmer.email, farmer.location) == (
        OLD_PHONE,
        "Ama Shared",
        None,
        "Kumasi",
    )
    assert membership.crop_type is None


def test_shared_member_profile_still_saves_with_unchanged_identity(
    client, db, auth_enabled, farmer, coop_a, coop_b
):
    """The dashboard sends every field, and shows a missing email as ''."""
    membership = _join(db, farmer, coop_a, "100001")
    _join(db, farmer, coop_b, "100002")
    response = client.put(
        f"/farmers/{membership.id}",
        json={
            "name": "Ama Shared",
            "phone": "+233241111111",
            "email": "",
            "location": "Kumasi",
            "crop_type": "Maize",
        },
        headers=_headers(db, coop_a),
    )
    assert response.status_code == 200, response.text
    assert response.json()["crop_type"] == "Maize"


def test_admin_can_change_phone_of_own_member(client, db, auth_enabled, farmer, coop_a):
    membership = _join(db, farmer, coop_a, "100001")
    response = client.put(
        f"/farmers/{membership.id}",
        json={"phone": NEW_PHONE},
        headers=_headers(db, coop_a),
    )
    assert response.status_code == 200, response.text
    assert response.json()["phone"] == NEW_PHONE


def _link_phone(client, coop_code, farmer_code):
    first = {"sessionId": "link", "new": True, "msisdn": NEW_PHONE, "message": ""}
    client.post("/webhooks/ussd", json=first)
    for message in (LINK_OPTION, coop_code, farmer_code):
        response = client.post(
            "/webhooks/ussd", json={**first, "new": False, "message": message}
        )
    return response.json()["message"]


def test_ussd_link_cannot_redirect_a_shared_farmer(client, db, farmer, coop_a, coop_b):
    _join(db, farmer, coop_a, "100001")
    _join(db, farmer, coop_b, "100002")
    assert _link_phone(client, "1111", "100001") == LINK_SHARED_MSG
    db.expire_all()
    assert farmer.phone == OLD_PHONE


def test_ussd_link_still_works_for_one_cooperative(client, db, farmer, coop_a):
    _join(db, farmer, coop_a, "100001")
    _link_phone(client, "1111", "100001")
    db.expire_all()
    assert farmer.phone == NEW_PHONE


# --- Cooperative wallet -----------------------------------------------------


def test_admin_cannot_point_wallet_at_another_account(
    client, db, auth_enabled, coop_a, coop_b
):
    response = client.put(
        f"/cooperatives/{coop_a.id}",
        json={"name": "Renamed", "wallet_account_id": coop_b.wallet_account_id},
        headers=_headers(db, coop_a),
    )
    assert response.status_code == 403
    db.expire_all()
    assert (coop_a.name, coop_a.wallet_account_id) == ("A", "WALLET-A")


@pytest.mark.parametrize("wallet", ["WALLET-A", "", None])
def test_settings_save_with_unchanged_or_blank_wallet(
    client, db, auth_enabled, coop_a, wallet
):
    """An already-open older dashboard still sends the field."""
    response = client.put(
        f"/cooperatives/{coop_a.id}",
        json={"name": "Renamed", "wallet_account_id": wallet},
        headers=_headers(db, coop_a),
    )
    assert response.status_code == 200, response.text
    assert response.json()["name"] == "Renamed"
    assert response.json()["wallet_account_id"] == "WALLET-A"
