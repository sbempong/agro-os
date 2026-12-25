"""Batch reads and writes that replace one request per member or per sale."""

from datetime import datetime

import pytest

from app.models.models import (
    AggregationBatch,
    Buyer,
    BuyerPaymentReceipt,
    CooperativeAttendance,
    ProduceSale,
)
from tests.test_auth_rbac import _tenant
from tests.test_auth_rbac import auth_enabled as auth_enabled


@pytest.fixture()
def members(client, cooperative):
    created = []
    for index in range(3):
        response = client.post(
            "/farmers/",
            json={
                "name": f"Member {index}",
                "phone": f"+23355200000{index}",
                "cooperative_id": cooperative["id"],
            },
        )
        assert response.status_code == 201, response.text
        created.append(response.json()["id"])
    return created


def _meeting(cooperative_id, attendance, **changes):
    return {
        "cooperative_id": cooperative_id,
        "event_name": "Monthly General Meeting",
        "event_date": "2026-09-20",
        "records": [
            {"farmer_id": member, "attended": attended}
            for member, attended in attendance.items()
        ],
        **changes,
    }


def test_meeting_is_recorded_in_one_request(client, cooperative, members):
    first, second, third = members
    response = client.post(
        "/meetings/attendance",
        json=_meeting(cooperative["id"], {first: True, second: False, third: True}),
    )
    assert response.status_code == 201, response.text
    assert response.json() == {"recorded": 3, "present": 2}

    page = client.get(
        "/meetings/attendance", params={"cooperative_id": cooperative["id"], "limit": 2}
    ).json()
    assert page["total"] == 3
    assert [row["member_name"] for row in page["items"]] == ["Member 2", "Member 1"]
    # The per-member endpoint still reads the same rows.
    single = client.get(f"/farmers/{second}/attendance").json()
    assert [row["attended"] for row in single] == [False]


def test_unknown_member_records_nothing(client, db, cooperative, members):
    response = client.post(
        "/meetings/attendance",
        json=_meeting(cooperative["id"], {members[0]: True, 999999: True}),
    )
    assert response.status_code == 404
    assert db.query(CooperativeAttendance).filter_by(farmer_id=members[0]).count() == 0


def test_repeating_a_meeting_updates_it(client, cooperative, members):
    first, second, _ = members
    url = "/meetings/attendance"
    assert client.post(
        url, json=_meeting(cooperative["id"], {first: True})
    ).status_code == 201
    retry = _meeting(
        cooperative["id"],
        {first: False, second: True},
        event_name=" Monthly General Meeting ",
        event_date="2026-09-20T00:00:00Z",
    )
    assert client.post(url, json=retry).status_code == 201

    rows = client.get(url, params={"cooperative_id": cooperative["id"]}).json()
    assert rows["total"] == 2
    assert {r["farmer_id"]: r["attended"] for r in rows["items"]} == {
        first: False,
        second: True,
    }


@pytest.mark.parametrize("change", [{"records": []}, {"event_name": "  "}])
def test_incomplete_meetings_are_rejected(client, cooperative, members, change):
    payload = _meeting(cooperative["id"], {members[0]: True}, **change)
    assert client.post("/meetings/attendance", json=payload).status_code == 422


def test_member_listed_twice_is_rejected(client, cooperative, members):
    payload = _meeting(cooperative["id"], {members[0]: True})
    payload["records"] *= 2
    assert client.post("/meetings/attendance", json=payload).status_code == 422


def test_meeting_attendance_is_tenant_scoped(client, db, auth_enabled):
    _, _, own, headers = _tenant(db, "71", role="finance_officer")
    other_coop, _, stranger, other_headers = _tenant(db, "72")
    url = "/meetings/attendance"
    assert client.get(url).status_code == 401

    mixed = _meeting(other_coop.id, {own.id: True, stranger.id: True})
    assert client.post(url, headers=headers, json=mixed).status_code == 404
    assert db.query(CooperativeAttendance).count() == 0

    own_only = _meeting(other_coop.id, {own.id: True})
    assert client.post(url, headers=headers, json=own_only).status_code == 201
    seen = client.get(url, headers=other_headers).json()
    assert seen == {"items": [], "total": 0}


def test_meeting_recording_keeps_the_single_record_roles(
    client, db, auth_enabled
):
    _, _, member, headers = _tenant(db, "73", role="sales_officer")
    response = client.post(
        "/meetings/attendance",
        headers=headers,
        json=_meeting(None, {member.id: True}),
    )
    assert response.status_code == 403


def test_all_receipts_come_back_in_one_request(client, db, auth_enabled):
    expected = {}
    for suffix in ("74", "75"):
        coop, _, _, headers = _tenant(db, suffix, role="sales_officer")
        buyer = Buyer(cooperative_id=coop.id, name="Buyer", created_by="t")
        db.add(buyer)
        db.flush()
        references = []
        for index in range(2):
            batch = AggregationBatch(
                cooperative_id=coop.id,
                code=f"B{index}",
                crop_type="Maize",
                created_by="t",
            )
            db.add(batch)
            db.flush()
            sale = ProduceSale(
                cooperative_id=coop.id,
                aggregation_batch_id=batch.id,
                buyer_id=buyer.id,
                quantity_kg=1,
                unit_price=1,
                gross_amount=1,
                created_by="t",
            )
            db.add(sale)
            db.flush()
            for part in range(2):
                reference = f"{suffix}-{index}-{part}"
                references.append((sale.id, reference))
                db.add(
                    BuyerPaymentReceipt(
                        cooperative_id=coop.id,
                        sale_id=sale.id,
                        amount=1,
                        reference=reference,
                        submitted_by="t",
                        created_at=datetime(2026, 1, 1),
                    )
                )
        db.commit()
        expected[suffix] = (headers, references)

    assert client.get("/sales/receipts").status_code == 401
    for headers, references in expected.values():
        rows = client.get("/sales/receipts", headers=headers).json()
        assert [(row["sale_id"], row["reference"]) for row in rows] == references
