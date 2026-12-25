"""Route-specific abuse protection tests."""

import pytest
from starlette.requests import Request

from app.config import get_settings
from app.middleware.rate_limit import RateLimitStore, client_address, rate_limiter


@pytest.fixture(autouse=True)
def isolated_limiter():
    rate_limiter.reset()
    yield
    rate_limiter.reset()
    get_settings.cache_clear()


def test_login_limit_returns_429_and_retry_after(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_LOGIN_PER_MINUTE", "2")
    get_settings.cache_clear()

    for _ in range(2):
        response = client.post(
            "/auth/login",
            json={"email": "missing@example.com", "password": "wrong"},
        )
        assert response.status_code == 401

    limited = client.post(
        "/auth/login",
        json={"email": "missing@example.com", "password": "wrong"},
    )
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) >= 1


def test_webhook_limit_allows_provider_retries_then_limits(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_WEBHOOK_PER_MINUTE", "2")
    get_settings.cache_clear()

    for _ in range(2):
        response = client.post("/webhooks/moolre/payment", content=b"not-json")
        assert response.status_code == 400

    limited = client.post("/webhooks/moolre/payment", content=b"not-json")
    assert limited.status_code == 429
    assert "Retry-After" in limited.headers


def test_health_endpoints_are_exempt(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_LOGIN_PER_MINUTE", "1")
    get_settings.cache_clear()

    for _ in range(5):
        assert client.get("/health/live").status_code == 200



@pytest.mark.parametrize(
    "path",
    [
        "/auth/signup",
        "/auth/password-reset-request",
        "/auth/password-reset-confirm",
        "/auth/invite",
        "/auth/accept-invite",
        "/auth/change-password",
        "/auth/refresh",
        "/subscriptions/pre-checkout",
    ],
)
def test_account_endpoints_are_limited(client, monkeypatch, path):
    monkeypatch.setenv("RATE_LIMIT_AUTH_PER_MINUTE", "2")
    monkeypatch.setenv("RATE_LIMIT_REFRESH_PER_MINUTE", "2")
    get_settings.cache_clear()
    statuses = [client.post(path, json={}).status_code for _ in range(3)]
    assert 429 not in statuses[:2]
    assert statuses[2] == 429


def _request(peer: str = "10.0.0.1", forwarded: str | None = None) -> Request:
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded else []
    return Request({"type": "http", "client": (peer, 1234), "headers": headers})


@pytest.mark.parametrize(
    ("hops", "forwarded", "expected"),
    [
        (0, "203.0.113.9", "10.0.0.1"),  # default: the header is ignored
        (1, "203.0.113.9", "203.0.113.9"),
        (1, "1.1.1.1, 203.0.113.9", "203.0.113.9"),  # spoofed prefix
        (2, "1.1.1.1, 203.0.113.9, 172.16.0.1", "203.0.113.9"),
        (2, "203.0.113.9", "10.0.0.1"),  # shorter than expected: do not trust it
        (1, "not-an-address", "10.0.0.1"),
        (1, None, "10.0.0.1"),
        (1, "2001:db8:1:2:3:4:5:6", "2001:db8:1:2::/64"),
    ],
)
def test_client_address_counts_trusted_proxies_from_the_right(monkeypatch, hops, forwarded, expected):
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", str(hops))
    get_settings.cache_clear()
    assert client_address(_request(forwarded=forwarded)) == expected


def _attempt(client, address: str, password: str = "wrong", email: str = "admin@agroos.demo"):
    return client.post(
        "/auth/login",
        json={"email": email, "password": password},
        headers={"X-Forwarded-For": address},
    ).status_code


def test_guessing_one_account_from_many_addresses_is_limited(client, demo_admin, monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "1")
    monkeypatch.setenv("RATE_LIMIT_LOGIN_PER_ACCOUNT_IP", "2")
    monkeypatch.setenv("RATE_LIMIT_LOGIN_PER_ACCOUNT", "5")
    get_settings.cache_clear()
    owner = "198.51.100.7"
    assert _attempt(client, owner, "demo1234") == 200

    # One address is stopped by its own cap and cannot use up the account's.
    assert [_attempt(client, "203.0.113.1") for _ in range(6)] == [401, 401, 429, 429, 429, 429]
    # More addresses exhaust the account-wide cap; changing case does not help.
    assert _attempt(client, "203.0.113.2", email="ADMIN@agroos.demo") == 401
    assert _attempt(client, "203.0.113.3") == 401
    assert _attempt(client, "203.0.113.4") == 429
    # The owner's usual address still works, as do other accounts.
    assert _attempt(client, owner, "demo1234") == 200
    assert _attempt(client, "203.0.113.4", email="someone@example.com") == 401


def test_account_limits_wait_for_a_reliable_address_on_render(client, demo_admin, monkeypatch):
    """Otherwise every visitor shares the proxy's address and anyone could lock out anyone."""
    monkeypatch.setenv("RATE_LIMIT_LOGIN_PER_ACCOUNT_IP", "1")
    monkeypatch.setenv("RENDER", "true")
    get_settings.cache_clear()
    assert [_attempt(client, "203.0.113.1") for _ in range(3)] == [401, 401, 401]


def test_store_drops_expired_keys_and_caps_the_rest():
    store = RateLimitStore(max_keys=3)
    for index in range(10):
        store.check(rule="r", client=str(index), limit=1, window_seconds=60, now=1000.0)
    assert len(store._requests) == 3
    store.check(rule="r", client="later", limit=1, window_seconds=60, now=1100.0)
    assert set(store._requests) == {("r", "later")}
