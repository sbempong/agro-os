"""Dashboard figures must cover the whole cooperative, not the first page."""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import event

from app.agro_ai.db_bridge import get_assessment_from_db, list_assessments_from_db
from app.agro_ai.runtime import agro_ai
from app.models.models import (
    Cooperative,
    CooperativeAttendance,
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
from app.services.transaction_finalizer import finalize_transaction
from tests.test_auth_rbac import _tenant
from tests.test_auth_rbac import auth_enabled as auth_enabled

MEMBERS = 130


def _add_members(db, cooperative_id, count, *, prefix="024", score=70.0):
    people = [
        Farmer(name=f"Member {index:04d}", phone=f"{prefix}{index:07d}")
        for index in range(count)
    ]
    db.add_all(people)
    db.flush()
    members = [
        CooperativeMembership(
            farmer_id=person.id, cooperative_id=cooperative_id, trust_score=score
        )
        for person in people
    ]
    db.add_all(members)
    db.flush()
    return members


@pytest.fixture()
def large_coop(db):
    """More members and payments than one page of any list endpoint."""
    coop = Cooperative(name="Large", currency="GHS")
    other = Cooperative(name="Neighbour", currency="GHS")
    db.add_all([coop, other])
    db.flush()
    members = _add_members(db, coop.id, MEMBERS)
    for member in members[:20]:
        member.trust_score = 40.0
        member.membership_status = MembershipStatus.suspended
    members[-1].trust_score = 95.0
    members[-1].sms_consent = True
    members[0].sms_consent = True  # suspended, so not reachable
    members[1].created_at = datetime.utcnow() - timedelta(days=400)
    stranger = _add_members(db, other.id, 1, prefix="059", score=99.0)[0]

    same_moment = datetime(2026, 6, 1, 9, 0)
    paid = dict(status=TransactionStatus.completed, created_at=same_moment)
    for member in members:
        db.add(
            Transaction(
                farmer_id=member.id,
                transaction_type=TransactionType.dues,
                amount=10.0,
                channel="13",
                **paid,
            )
        )
    first = members[0].id
    db.add_all(
        [
            Transaction(
                farmer_id=first,
                transaction_type=TransactionType.repayment,
                amount=200.0,
                channel="card",
                **paid,
            ),
            Transaction(
                farmer_id=first,
                transaction_type=TransactionType.dues,
                amount=5.0,
                initiation_channel="ussdk",
                **paid,
            ),
            Transaction(
                farmer_id=first,
                transaction_type=TransactionType.dues,
                amount=7.0,
                status=TransactionStatus.pending,
            ),
            # Money going out is not a collection.
            Transaction(
                farmer_id=first,
                transaction_type=TransactionType.loan,
                amount=9000.0,
                channel="13",
                **paid,
            ),
            Transaction(
                farmer_id=stranger.id,
                transaction_type=TransactionType.dues,
                amount=555.0,
                channel="13",
                **paid,
            ),
            Loan(farmer_id=stranger.id, amount=777, status=LoanStatus.disbursed),
        ]
    )
    for index in range(105):
        db.add(
            Loan(
                farmer_id=first,
                amount=100,
                status=LoanStatus.disbursed if index % 5 else LoanStatus.requested,
                created_at=same_moment,
            )
        )
        db.add(
            Production(
                farmer_id=first,
                product_name="Maize",
                unit="kg",
                quantity=2,
                expected_quantity=3,
                created_at=same_moment,
            )
        )
    db.add(Production(farmer_id=first, crop_type="Cocoa", unit="kg", quantity_kg=8))
    db.add(Production(farmer_id=first, product_name="Eggs", unit="crates", quantity=4))
    db.commit()
    return coop


def _all_pages(client, path, coop, limit):
    rows, skip = [], 0
    while True:
        response = client.get(
            path, params={"cooperative_id": coop.id, "skip": skip, "limit": limit}
        )
        assert response.status_code == 200, response.text
        body = response.json()
        rows += body["items"]
        skip += limit
        if skip >= body["total"]:
            return rows, body["total"]


def test_summary_counts_every_member_and_payment(client, large_coop):
    response = client.get(
        "/dashboard/summary", params={"cooperative_id": large_coop.id}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    expected_average = round((20 * 40 + 109 * 70 + 95) / MEMBERS, 1)
    assert body["members"] == {
        "total": MEMBERS,
        "active": MEMBERS - 20,
        "joined_recently": MEMBERS - 1,
        "credit_eligible": 110,
        "needs_review": 20,
        "average_trust_score": expected_average,
        "sms_reachable": 1,
    }
    assert body["dues"] == {"collected_amount": 1305.0, "completed_count": 131}
    # The best score belongs to the member sorted last by name.
    assert body["top_members"][0]["trust_score"] == 95.0
    assert len(body["top_members"]) == 4
    assert [m["trust_score"] for m in body["review_members"]] == [40.0] * 3
    assert len(body["recent_transactions"]) == 5
    assert body["recent_transactions"][0]["member_name"] == "Member 0000"


def test_summary_of_an_empty_cooperative(client, cooperative):
    body = client.get(
        "/dashboard/summary", params={"cooperative_id": cooperative["id"]}
    ).json()
    assert body["members"]["total"] == 0
    assert body["members"]["average_trust_score"] is None
    assert body["dues"] == {"collected_amount": 0.0, "completed_count": 0}
    assert body["recent_transactions"] == []


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/dashboard/members", MEMBERS),
        ("/dashboard/transactions", MEMBERS + 4),
        ("/dashboard/loans", 105),
        ("/dashboard/productions", 107),
    ],
)
def test_pages_cover_every_record_once(client, large_coop, path, expected):
    """Rows share names and timestamps, so only the id keeps the order stable."""
    rows, total = _all_pages(client, path, large_coop, 50)
    assert total == expected
    assert len({row["id"] for row in rows}) == len(rows) == expected
    whole, _ = _all_pages(client, path, large_coop, 500)
    assert [row["id"] for row in whole] == [row["id"] for row in rows]


def test_page_stats_are_cooperative_wide(client, large_coop):
    def first_page(name):
        return client.get(
            f"/dashboard/{name}", params={"cooperative_id": large_coop.id, "limit": 1}
        ).json()

    assert first_page("transactions")["stats"] == {
        "collected_amount": 1505.0,
        "completed_count": 132,
        "ussd_amount": 1305.0,
        "other_channel_amount": 200.0,
    }
    assert first_page("loans")["stats"] == {
        "disbursed_count": 84,
        "disbursed_amount": 8400.0,
        "requested_count": 21,
        "requested_amount": 2100.0,
    }
    assert first_page("productions")["stats"] == {
        "actual_by_unit": {"kg": 218.0, "crates": 4.0},
        "expected_by_unit": {"kg": 315.0},
        "top_product": "Maize",
        "top_product_count": 105,
    }
    later = client.get(
        "/dashboard/loans", params={"cooperative_id": large_coop.id, "skip": 1}
    )
    assert later.json()["stats"] is None


def test_page_size_is_bounded(client, large_coop):
    response = client.get(
        "/dashboard/members", params={"cooperative_id": large_coop.id, "limit": 501}
    )
    assert response.status_code == 422


@pytest.mark.parametrize(
    "path", ["summary", "members", "transactions", "loans", "productions"]
)
def test_dashboard_reads_ignore_a_foreign_cooperative_id(
    client, db, auth_enabled, path
):
    own, _, member, headers = _tenant(db, "61")
    other, _, _, _ = _tenant(db, "62")
    assert client.get(f"/dashboard/{path}").status_code == 401

    body = client.get(
        f"/dashboard/{path}", headers=headers, params={"cooperative_id": other.id}
    ).json()
    if path == "summary":
        assert body["members"]["total"] == 1
        assert [m["id"] for m in body["review_members"]] == [member.id]
    elif path == "members":
        assert [m["id"] for m in body["items"]] == [member.id]
    else:
        assert body["total"] == 0


@pytest.mark.parametrize("role", ["sales_officer", "field_officer"])
def test_finance_pages_need_a_finance_role(client, db, auth_enabled, role):
    _, _, _, headers = _tenant(db, "63", role=role)
    assert client.get("/dashboard/summary", headers=headers).status_code == 200
    for path in ("transactions", "loans"):
        assert client.get(f"/dashboard/{path}", headers=headers).status_code == 403


def test_loans_page_keeps_the_plan_gate(client, db, auth_enabled):
    coop, _, _, headers = _tenant(db, "64")
    coop.subscription_plan = "starter"
    db.commit()
    response = client.get("/dashboard/loans", headers=headers)
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "feature_not_in_plan"


# ---------------------------------------------------------------------------
# Agro-AI assessments
# ---------------------------------------------------------------------------


def _count_statements(db, operation):
    statements = []

    def record(_conn, _cursor, statement, *_):
        statements.append(statement)

    bind = db.get_bind()
    event.listen(bind, "before_cursor_execute", record)
    try:
        result = operation()
    finally:
        event.remove(bind, "before_cursor_execute", record)
    return result, len(statements)


def _assessed_coop(db, members):
    coop = Cooperative(name=f"Assessed {members}", currency="GHS")
    db.add(coop)
    db.flush()
    rows = _add_members(db, coop.id, members, prefix=f"02{members % 10}")
    now = datetime.utcnow()
    for index, member in enumerate(rows):
        if index % 4 == 3:
            continue  # a member with no history keeps the neutral defaults
        db.add_all(
            [
                Transaction(
                    farmer_id=member.id,
                    transaction_type=TransactionType.dues,
                    amount=33.3 + index,
                    status=TransactionStatus.completed,
                    created_at=now - timedelta(days=200 * (index % 3)),
                ),
                Transaction(
                    farmer_id=member.id,
                    transaction_type=TransactionType.dues,
                    amount=12.5,
                    status=(
                        TransactionStatus.pending
                        if index % 2
                        else TransactionStatus.failed
                    ),
                ),
                Transaction(
                    farmer_id=member.id,
                    transaction_type=TransactionType.repayment,
                    amount=900,
                    status=TransactionStatus.completed,
                ),
                Production(farmer_id=member.id, expected_kg=10, quantity_kg=index),
                CooperativeAttendance(
                    farmer_id=member.id,
                    event_name="AGM",
                    event_date=now,
                    attended=bool(index % 2),
                ),
                Loan(
                    farmer_id=member.id,
                    amount=250,
                    status=LoanStatus.repaid if index % 2 else LoanStatus.disbursed,
                ),
            ]
        )
    db.commit()
    return coop.id, [member.id for member in rows]


def test_assessment_list_query_count_does_not_grow_with_members(db):
    counts = []
    for size in (3, 24):
        coop_id, ids = _assessed_coop(db, size)
        db.expunge_all()
        result, statements = _count_statements(
            db,
            lambda coop_id=coop_id: list_assessments_from_db(
                db, agro_ai, cooperative_id=coop_id
            ),
        )
        assert [row["farmer_id"] for row in result] == [f"GH-{i:04d}" for i in ids]
        counts.append(statements)
    assert counts[0] == counts[1]
    assert counts[1] <= 6


def test_assessment_list_matches_single_assessments(db):
    coop_id, ids = _assessed_coop(db, 12)
    listed = list_assessments_from_db(db, agro_ai, cooperative_id=coop_id)
    assert listed == [
        get_assessment_from_db(str(i), db, agro_ai, cooperative_id=coop_id) for i in ids
    ]
    # Member 1: one completed and one pending due, a tenth of the expected
    # harvest (not dated), attended, one repaid loan.
    second = listed[1]
    assert second["dues_status"] == "Pending"
    assert second["features"] == {
        "dues_payment_rate": 0.5,
        "on_time_payment_rate": 1.0,
        "yield_performance": 0.35,
        "attendance_rate": 1.0,
        "acreage": 2.5,
        "cooperative_tenure_months": 1,
        "prior_loans_repaid": 1.0,
        "outstanding_balance_ratio": 0.0,
        "savings_rate": 0.286,
    }
    no_history = listed[3]
    assert no_history["dues_status"] == "Paid"
    assert no_history["features"]["yield_performance"] == 0.55


def test_payment_confirmed_after_expiry_joins_the_totals(client, db, transaction):
    row = db.get(Transaction, transaction["id"])
    row.customer_action = "approval"
    row.action_expires_at = datetime.utcnow() - timedelta(minutes=1)
    db.commit()
    scope = {"cooperative_id": row.farmer.cooperative_id}

    page = client.get("/dashboard/transactions", params=scope).json()
    assert page["items"][0]["status"] == "failed"
    assert page["items"][0]["customer_action"] == "expired"
    assert page["stats"]["collected_amount"] == 0

    finalize_transaction(db, row.id, status="completed", amount=row.amount)
    page = client.get("/dashboard/transactions", params=scope).json()
    assert page["items"][0]["status"] == "completed"
    assert page["stats"]["collected_amount"] == 50
    summary = client.get("/dashboard/summary", params=scope).json()
    assert summary["dues"] == {"collected_amount": 50, "completed_count": 1}
