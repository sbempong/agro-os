"""Small route-aware sliding-window rate limiter.

Counters live in this process: they reset on restart and are not shared, so
running N workers or instances multiplies every limit by N. Move
``RateLimitStore`` to a shared store before scaling out.
"""

from __future__ import annotations

import ipaddress
import logging
import math
import time
from collections import deque
from threading import Lock

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import get_settings

logger = logging.getLogger("agroos.rate_limit")

_ACCOUNT_WINDOW_SECONDS = 15 * 60
_KNOWN_ADDRESS_SECONDS = 7 * 24 * 60 * 60


class RateLimitStore:
    """Process-local request timestamps, isolated behind a resettable API.

    Memory is bounded: expired keys are swept once a minute, and at
    ``max_keys`` the oldest key makes room for the new one.
    """

    _SWEEP_SECONDS = 60

    def __init__(self, max_keys: int = 50_000) -> None:
        self._requests: dict[tuple[str, str], deque[float]] = {}
        self._windows: dict[str, int] = {}
        self._max_keys = max_keys
        self._last_sweep = 0.0
        self._lock = Lock()

    def _timestamps(self, key: tuple[str, str], window_seconds: int, current: float) -> deque[float]:
        """Live timestamps for ``key``, created if missing. Caller holds the lock."""
        self._windows[key[0]] = window_seconds
        if current - self._last_sweep >= self._SWEEP_SECONDS:
            self._last_sweep = current
            self._requests = {
                existing: times
                for existing, times in self._requests.items()
                if times and times[-1] > current - self._windows[existing[0]]
            }
        if key not in self._requests:
            if len(self._requests) >= self._max_keys:
                del self._requests[next(iter(self._requests))]
            self._requests[key] = deque()
        timestamps = self._requests[key]
        while timestamps and timestamps[0] <= current - window_seconds:
            timestamps.popleft()
        return timestamps

    def check(
        self,
        *,
        rule: str,
        client: str,
        limit: int,
        window_seconds: int,
        now: float | None = None,
    ) -> tuple[bool, int]:
        current = time.monotonic() if now is None else now
        with self._lock:
            timestamps = self._timestamps((rule, client), window_seconds, current)
            if len(timestamps) >= limit:
                retry_after = max(1, math.ceil(timestamps[0] + window_seconds - current))
                return False, retry_after
            timestamps.append(current)
        return True, 0

    def remember(self, *, rule: str, client: str, window_seconds: int) -> None:
        """Mark ``client`` as seen now, for ``is_remembered``."""
        current = time.monotonic()
        with self._lock:
            timestamps = self._timestamps((rule, client), window_seconds, current)
            timestamps.clear()
            timestamps.append(current)

    def is_remembered(self, *, rule: str, client: str, window_seconds: int) -> bool:
        with self._lock:
            timestamps = self._requests.get((rule, client))
            return bool(timestamps) and timestamps[-1] > time.monotonic() - window_seconds

    def forget(self, *, rule: str, client: str) -> None:
        with self._lock:
            self._requests.pop((rule, client), None)

    def reset(self) -> None:
        with self._lock:
            self._requests.clear()


rate_limiter = RateLimitStore()


def client_address(request: Request) -> str:
    """The caller's address, for use as a rate-limit key.

    ``X-Forwarded-For`` can be sent by anyone, but each proxy appends the
    address it saw, so only the last ``trusted_proxy_hops`` entries are ours.
    The earliest of those is the client; anything further left is ignored.
    """
    peer = request.client.host if request.client else "unknown"
    candidates = [peer]
    hops = get_settings().trusted_proxy_hops
    if hops:
        forwarded = ",".join(request.headers.getlist("x-forwarded-for")).split(",")
        if len(forwarded) >= hops:
            candidates.insert(0, forwarded[-hops].strip())
    for candidate in candidates:
        try:
            address = ipaddress.ip_address(candidate)
            break
        except ValueError:
            continue
    else:
        return peer
    if address.version == 6:
        if address.ipv4_mapped:
            return str(address.ipv4_mapped)
        # One subscriber normally controls a whole /64.
        return str(ipaddress.ip_network((address, 64), strict=False))
    return str(address)


def enforce_login_limits(request: Request, email: str) -> None:
    """Limit password guessing against one account; raises 429.

    Attempts from one address are capped first, and refused ones do not count
    towards the account-wide cap. Reaching that cap therefore takes many
    addresses, and even then an address that recently signed in to the account
    is let through, so an attacker cannot easily lock its owner out.
    """
    settings = get_settings()
    if not settings.rate_limit_enabled or not settings.client_address_is_reliable:
        return
    account = email.strip().lower()
    account_address = f"{account}|{client_address(request)}"
    allowed, retry_after = rate_limiter.check(
        rule="login_account_ip",
        client=account_address,
        limit=settings.rate_limit_login_per_account_ip,
        window_seconds=_ACCOUNT_WINDOW_SECONDS,
    )
    if allowed and not rate_limiter.is_remembered(
        rule="login_known", client=account_address, window_seconds=_KNOWN_ADDRESS_SECONDS
    ):
        allowed, retry_after = rate_limiter.check(
            rule="login_account",
            client=account,
            limit=settings.rate_limit_login_per_account,
            window_seconds=_ACCOUNT_WINDOW_SECONDS,
        )
    if not allowed:
        logger.warning("Login limit reached for one account client=%s", client_address(request))
        raise HTTPException(
            status_code=429,
            detail="Too many sign-in attempts for this account. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )


def record_login_success(request: Request, email: str) -> None:
    account_address = f"{email.strip().lower()}|{client_address(request)}"
    rate_limiter.forget(rule="login_account_ip", client=account_address)
    rate_limiter.remember(rule="login_known", client=account_address, window_seconds=_KNOWN_ADDRESS_SECONDS)


# Each path gets its own bucket.
_AUTH_PATHS = frozenset({
    "/auth/signup",
    "/auth/password-reset-request",
    "/auth/password-reset-confirm",
    "/auth/invite",
    "/auth/accept-invite",
    "/auth/change-password",
    "/subscriptions/pre-checkout",
})


def _rule_for(request: Request) -> tuple[str, int, int] | None:
    if request.method != "POST":
        return None

    settings = get_settings()
    path = request.url.path
    if path == "/auth/login":
        return "login", settings.rate_limit_login_per_minute, 60
    if path == "/auth/refresh":
        return "refresh", settings.rate_limit_refresh_per_minute, 60
    if path in _AUTH_PATHS:
        return path, settings.rate_limit_auth_per_minute, 60
    if path == "/marketing/demo-bookings":
        return "demo_booking", settings.rate_limit_login_per_minute, 60
    webhook_paths = {
        settings.webhook_callback_path,
        "/webhooks/payment",
        "/webhooks/ussd",
        # Legacy provider-named aliases (see app/routes/webhooks.py).
        "/webhooks/moolre/payment",
        "/webhooks/moolre/ussd",
    }
    if path in webhook_paths or path.startswith("/ussdk/"):
        return "webhook", settings.rate_limit_webhook_per_minute, 60
    if path in {"/communications/sms/broadcast", "/communications/sms/dues-reminder"}:
        return "sms", settings.rate_limit_sms_per_minute, 60
    if path == "/transactions/dues/collect":
        return "dues", settings.rate_limit_dues_per_minute, 60
    return None


class RouteRateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        settings = get_settings()
        if not settings.rate_limit_enabled:
            return await call_next(request)

        rule = _rule_for(request)
        if rule is None:
            return await call_next(request)

        name, limit, window_seconds = rule
        client = client_address(request)
        allowed, retry_after = rate_limiter.check(
            rule=name,
            client=client,
            limit=limit,
            window_seconds=window_seconds,
        )
        if not allowed:
            logger.warning("Rate limit reached rule=%s client=%s", name, client)
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many requests. Please retry later."},
                headers={"Retry-After": str(retry_after)},
            )
        return await call_next(request)

