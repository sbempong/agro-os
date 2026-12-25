"""The live-provider check must never run without explicit confirmation."""

from unittest.mock import AsyncMock

import pytest

from scripts import check_moolre


@pytest.fixture()
def provider(monkeypatch):
    service = check_moolre.MoolreService
    calls = {
        "account_status": AsyncMock(return_value={"success": True}),
        "initiate_payment": AsyncMock(return_value={"success": True}),
    }
    for name, mock in calls.items():
        monkeypatch.setattr(service, name, mock)
    return calls


@pytest.mark.parametrize("argv", [[], ["--push-payment", "0241234567"]])
def test_refuses_without_the_confirmation_flag(provider, argv):
    assert check_moolre.main(argv) == check_moolre.EXIT_NOT_CONFIRMED
    provider["account_status"].assert_not_called()
    provider["initiate_payment"].assert_not_called()


def test_payment_prompt_needs_its_own_flag(provider):
    assert check_moolre.main(["--yes-call-provider"]) == 0
    provider["account_status"].assert_awaited_once()
    provider["initiate_payment"].assert_not_called()

    assert check_moolre.main(["--yes-call-provider", "--push-payment", "0241234567"]) == 0
    assert provider["initiate_payment"].await_args.kwargs["payer_phone"] == "0241234567"
