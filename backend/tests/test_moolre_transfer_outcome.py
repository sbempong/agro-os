"""Transfers must say when they may have gone through despite an error."""

import asyncio

import httpx
import pytest

from app.services.moolre_service import MoolreService

REJECTED = httpx.Response(200, json={"status": 0, "message": "Duplicate reference"})
ACCEPTED = httpx.Response(200, json={"status": 1, "data": {}})


def _transfer(monkeypatch, replies):
    service = MoolreService()
    replies = iter(replies)

    def handler(_request):
        reply = next(replies)
        if isinstance(reply, Exception):
            raise reply
        return reply

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(service, "_http_client", lambda: client)
    monkeypatch.setattr(service, "validate_payment_config", lambda *_a: None)
    return asyncio.run(
        service.initiate_transfer(
            receiver_phone="0241112277", amount=10, channel="1", external_ref="ref"
        )
    )


@pytest.mark.parametrize(
    ("replies", "success", "unknown"),
    [
        ([httpx.ReadTimeout("slow")] * 3, False, True),
        ([httpx.Response(502)] * 3, False, True),
        # The first attempt may have paid, so a later rejection proves nothing.
        ([httpx.ReadTimeout("slow"), REJECTED], False, True),
        ([httpx.ReadTimeout("slow"), ACCEPTED], True, False),
        ([httpx.ConnectError("down")] * 3, False, False),
        ([REJECTED], False, False),
    ],
)
def test_transfer_reports_unknown_outcome(monkeypatch, replies, success, unknown):
    result = _transfer(monkeypatch, replies)
    assert (result["success"], result["outcome_unknown"]) == (success, unknown)


@pytest.mark.parametrize(
    ("reply", "status", "unavailable"),
    [
        (httpx.Response(200, json={"status": 1, "data": {"txstatus": "2"}}), "failed", False),
        (httpx.Response(200, json={"status": 0, "data": None}), "pending", False),
        (httpx.Response(502), "pending", True),
        (httpx.ReadTimeout("slow"), "pending", True),
    ],
)
def test_status_check_says_when_there_was_no_answer(
    monkeypatch, reply, status, unavailable
):
    def handler(_request):
        if isinstance(reply, Exception):
            raise reply
        return reply

    service = MoolreService()
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(service, "_http_client", lambda: http)
    result = asyncio.run(service.payment_status("ref"))
    assert (result["status"], result["unavailable"]) == (status, unavailable)
