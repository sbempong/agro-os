"""Optional limits on who may lend how much."""

import pytest

from app.config import get_settings
from app.models.models import LoanStatus, User
from tests.test_payment_outcomes import _loan


def test_loan_ceiling_applies_to_requests_and_approvals(
    client, db, farmer, growth_plan, monkeypatch
):
    from app.services.loan_request_service import create_farmer_loan_request

    old = _loan(db, farmer, LoanStatus.requested, amount=900)
    monkeypatch.setenv("MAX_LOAN_AMOUNT", "500")
    get_settings.cache_clear()
    created = client.post("/loans/", json={"farmer_id": farmer["id"], "amount": 501})
    assert created.status_code == 422
    approved = client.post(f"/loans/{old.id}/approve", json={})
    assert approved.status_code == 409
    assert "limited to GHS 500.00" in approved.json()["detail"]
    with pytest.raises(ValueError, match="limited to GHS 500.00"):
        create_farmer_loan_request(
            membership=old.farmer, amount=501, purpose="Seed", db=db
        )


@pytest.mark.parametrize(("separate", "expected"), [("false", 200), ("true", 409)])
def test_separate_disburser_is_optional(
    db, farmer, client, provider, growth_plan, monkeypatch, separate, expected
):
    from app.services.auth_service import create_access_token

    monkeypatch.setenv("AUTH_ENABLED", "true")
    monkeypatch.setenv("SECRET_KEY", "payout-test-secret-key")
    monkeypatch.setenv("ADMIN_PASSWORD", "payout-test-password")
    monkeypatch.setenv("REQUIRE_SEPARATE_LOAN_DISBURSER", separate)
    get_settings.cache_clear()
    user = User(
        email="only-admin@example.com",
        hashed_password="x",
        role="admin",
        cooperative_id=farmer["cooperative_id"],
    )
    db.add(user)
    db.commit()
    loan = _loan(db, farmer)
    loan.approved_by = str(user.id)
    db.commit()
    headers = {"Authorization": f"Bearer {create_access_token({'sub': user.email})}"}
    response = client.post(f"/loans/{loan.id}/disburse", headers=headers)
    assert response.status_code == expected, response.text
