"""The platform fee taken after a member payment."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from app.config import get_settings
from app.models.models import AdminAuditLog, Cooperative, TransactionType
from app.routes import webhooks
from tests.test_payment_outcomes import _actions, _tx, _webhook


def _sweep(db, farmer, monkeypatch):
    db.get(Cooperative, farmer["cooperative_id"]).wallet_account_id = "COOP-WALLET"
    db.commit()
    monkeypatch.setattr(
        webhooks.CommunicationsService,
        "send_payment_confirmation",
        AsyncMock(side_effect=RuntimeError("SMS down")),
    )
    tx = _tx(db, farmer, TransactionType.dues, provider_payment_ref="fee")
    _, (task,) = _webhook(db, "fee")
    monkeypatch.setattr(webhooks, "get_db", lambda: (session for session in [db]))
    asyncio.run(task())
    return tx


def test_platform_fee_has_a_stable_reference_and_configurable_rate(
    client, db, farmer, provider, monkeypatch
):
    monkeypatch.setenv("PLATFORM_FEE_PERCENT", "1.5")
    get_settings.cache_clear()
    tx = _sweep(db, farmer, monkeypatch)
    sent = provider["internal_transfer"].await_args.kwargs
    assert sent["amount"] == 3.75
    assert sent["external_ref"] == f"99{tx.id:010d}"
    assert "platform_fee.failed" not in _actions(db)


@pytest.mark.parametrize(
    ("answer", "action"),
    [
        ({"return_value": {"success": False, "message": "No funds"}}, "platform_fee.failed"),
        ({"side_effect": TimeoutError("slow")}, "platform_fee.unconfirmed"),
    ],
)
def test_failed_platform_fee_leaves_a_record(
    client, db, farmer, provider, monkeypatch, answer, action
):
    provider["internal_transfer"].configure_mock(**answer)
    tx = _sweep(db, farmer, monkeypatch)
    assert provider["internal_transfer"].await_args.kwargs["amount"] == 5.0
    entry = db.query(AdminAuditLog).filter_by(action=action).one()
    assert entry.resource_id == str(tx.id)
    assert "amount=5.00" in entry.details
