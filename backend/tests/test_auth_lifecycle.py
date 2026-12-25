"""Staff auth lifecycle: short access tokens, rotating refresh, email port (#248)."""

from datetime import datetime, timedelta

import pytest

from app.config import Settings, get_settings
from app.models.models import Cooperative, StaffRefreshToken, User
from app.services.auth_service import (
    REFRESH_REUSE_GRACE,
    _hash_refresh_token,
    create_access_token,
    get_password_hash,
    verify_password,
)
from app.services.providers.factory import reset_providers


@pytest.fixture()
def auth_enabled(monkeypatch):
    monkeypatch.setenv("AUTH_ENABLED", "true")
    monkeypatch.setenv("SECRET_KEY", "test-lifecycle-secret-key")
    monkeypatch.setenv("ADMIN_PASSWORD", "test-lifecycle-admin-password")
    get_settings.cache_clear()
    reset_providers()
    yield
    get_settings.cache_clear()
    reset_providers()


def _coop_user(db, suffix: str = "1"):
    cooperative = Cooperative(
        name=f"Lifecycle {suffix}",
        currency="GHS",
        subscription_plan="growth",
        subscription_band="base",
        subscription_status="active",
        subscription_expires_at=datetime.utcnow() + timedelta(days=30),
    )
    db.add(cooperative)
    db.flush()
    user = User(
        email=f"admin-{suffix}@example.com",
        hashed_password=get_password_hash("password"),
        role="admin",
        cooperative_id=cooperative.id,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return cooperative, user


def _age_rotation(db, raw_token: str, age: timedelta):
    record = db.query(StaffRefreshToken).filter_by(token_hash=_hash_refresh_token(raw_token)).one()
    record.revoked_at = datetime.utcnow() - age
    db.commit()


def _login(client, email: str, password: str = "password"):
    return client.post("/auth/login", json={"email": email, "password": password})


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _pending_invite(client, user, email: str) -> str:
    """Invite ``email`` and return the raw invite token."""
    headers = _bearer(_login(client, user.email).json()["access_token"])
    invited = client.post("/auth/invite", headers=headers, json={"email": email, "role": "finance_officer"})
    assert invited.status_code == 201, invited.text
    return invited.json()["delivery"]["invite_link"].split("invite=")[1]


def test_production_defaults_to_sixty_minute_access_tokens():
    settings = Settings.model_construct(app_env="production", access_token_expire_minutes=0)
    assert settings.effective_access_token_minutes == 60
    settings = Settings.model_construct(app_env="development", access_token_expire_minutes=0)
    assert settings.effective_access_token_minutes == 60 * 24 * 7


def test_production_rejects_access_tokens_longer_than_a_day():
    with pytest.raises(ValueError, match="ACCESS_TOKEN_EXPIRE_MINUTES"):
        Settings(
            _env_file=None,
            app_env="production",
            secret_key="strong-secret-key",
            admin_password="strong-password",
            database_url="postgresql://user:password@db.example.com:5432/agro_os",
            auth_enabled=True,
            moolre_webhook_secret="whsec",
            access_token_expire_minutes=60 * 24 * 7,
        )


def test_login_issues_rotating_refresh_token(client, db, auth_enabled):
    _coop_user(db)
    login = client.post("/auth/login", json={"email": "admin-1@example.com", "password": "password"})
    assert login.status_code == 200
    body = login.json()
    assert body["refresh_token"]
    assert body["expires_in"] > 0
    assert db.query(StaffRefreshToken).count() == 1


def test_refresh_rotates_and_rejects_replay(client, db, auth_enabled):
    _coop_user(db)
    first = client.post("/auth/login", json={"email": "admin-1@example.com", "password": "password"}).json()
    old = first["refresh_token"]
    refreshed = client.post("/auth/refresh", json={"refresh_token": old})
    assert refreshed.status_code == 200
    new = refreshed.json()["refresh_token"]
    assert new and new != old
    # Outside the grace window for two tabs refreshing at once.
    _age_rotation(db, old, REFRESH_REUSE_GRACE + timedelta(seconds=1))
    replay = client.post("/auth/refresh", json={"refresh_token": old})
    assert replay.status_code == 401
    # Replay of a rotated token revokes the family, so the new token dies too.
    assert client.post("/auth/refresh", json={"refresh_token": new}).status_code == 401


def test_logout_revokes_the_presented_refresh_token(client, db, auth_enabled):
    _coop_user(db)
    login = client.post("/auth/login", json={"email": "admin-1@example.com", "password": "password"}).json()
    assert client.post("/auth/logout", json={"refresh_token": login["refresh_token"]}).status_code == 204
    assert client.post("/auth/refresh", json={"refresh_token": login["refresh_token"]}).status_code == 401


def test_password_change_revokes_other_sessions_and_issues_a_new_one(client, db, auth_enabled):
    _coop_user(db, "2")
    other = client.post("/auth/login", json={"email": "admin-2@example.com", "password": "password"}).json()
    login = client.post("/auth/login", json={"email": "admin-2@example.com", "password": "password"}).json()
    changed = client.post(
        "/auth/change-password",
        headers={"Authorization": f"Bearer {login['access_token']}"},
        json={"current_password": "password", "new_password": "brand-new-password"},
    )
    assert changed.status_code == 200
    assert changed.json()["refresh_token"]
    assert client.post("/auth/refresh", json={"refresh_token": other["refresh_token"]}).status_code == 401
    assert client.post("/auth/refresh", json={"refresh_token": login["refresh_token"]}).status_code == 401
    assert client.post("/auth/refresh", json={"refresh_token": changed.json()["refresh_token"]}).status_code == 200


def test_invite_returns_a_link_when_email_is_logged(client, db, auth_enabled):
    coop, user = _coop_user(db, "3")
    login = client.post("/auth/login", json={"email": user.email, "password": "password"}).json()
    invited = client.post(
        "/auth/invite",
        headers={"Authorization": f"Bearer {login['access_token']}"},
        json={"email": "officer-3@example.com", "role": "finance_officer"},
    )
    assert invited.status_code == 201
    delivery = invited.json()["delivery"]
    assert delivery["channel"] == "log"
    assert delivery["delivered"] is False
    assert delivery["invite_link"]
    assert "/login?invite=" in delivery["invite_link"]


def test_password_reset_request_is_public_and_does_not_enumerate(client, db, auth_enabled):
    missing = client.post("/auth/password-reset-request", json={"email": "nobody@example.com"})
    assert missing.status_code == 200
    assert missing.json()["delivered"] is False
    _coop_user(db, "4")
    present = client.post("/auth/password-reset-request", json={"email": "admin-4@example.com"})
    assert present.status_code == 200
    assert present.json()["channel"] == "log"


# --- Password rules ---------------------------------------------------------


@pytest.mark.parametrize(
    ("password", "message"),
    [("seven77", "at least 8 characters"), ("é" * 37, "at most 72 bytes")],
)
def test_every_endpoint_that_sets_a_password_enforces_the_same_rule(client, db, auth_enabled, password, message):
    _, user = _coop_user(db, "10")
    headers = _bearer(_login(client, user.email).json()["access_token"])
    responses = [
        client.post(
            "/auth/signup",
            json={"email": "new-10@example.com", "password": password, "cooperative_name": "New"},
        ),
        client.post(
            "/auth/register",
            headers=headers,
            json={"email": "staff-10@example.com", "password": password, "role": "finance_officer"},
        ),
        client.post("/auth/password-reset-confirm", json={"reset_token": "x", "new_password": password}),
        client.post("/auth/accept-invite", json={"invite_token": "x", "password": password}),
        client.post(
            "/auth/change-password",
            headers=headers,
            json={"current_password": "password", "new_password": password},
        ),
    ]
    for response in responses:
        assert response.status_code == 422, response.request.url
        assert message in response.json()["detail"][0]["msg"]


def test_login_is_exempt_from_the_password_rule(client, db, auth_enabled):
    _, user = _coop_user(db, "11")
    user.hashed_password = get_password_hash("old")
    db.commit()
    assert _login(client, user.email, "old").status_code == 200
    # Too long for bcrypt: a wrong password, not a server error.
    assert _login(client, user.email, "x" * 100).status_code == 401


def test_change_password_requires_the_current_password(client, db, auth_enabled):
    _, user = _coop_user(db, "12")
    headers = _bearer(_login(client, user.email).json()["access_token"])

    missing = client.post("/auth/change-password", headers=headers, json={"new_password": "brand-new-password"})
    wrong = client.post(
        "/auth/change-password",
        headers=headers,
        json={"current_password": "not-the-password", "new_password": "brand-new-password"},
    )

    assert missing.status_code == 400
    assert wrong.status_code == 400
    assert _login(client, user.email).status_code == 200


# --- Access tokens end with the password ------------------------------------


@pytest.mark.parametrize("how", ["change", "reset"])
def test_access_tokens_stop_working_when_the_password_changes(client, db, auth_enabled, how):
    _, user = _coop_user(db, "13")
    old = _bearer(_login(client, user.email).json()["access_token"])
    assert client.get("/auth/me", headers=old).status_code == 200

    if how == "change":
        done = client.post(
            "/auth/change-password",
            headers=old,
            json={"current_password": "password", "new_password": "brand-new-password"},
        )
    else:
        client.post("/auth/password-reset-request", json={"email": user.email})
        done = client.post(
            "/auth/password-reset-confirm",
            json={"reset_token": user.reset_token, "new_password": "brand-new-password"},
        )
    assert done.status_code == 200

    assert client.get("/auth/me", headers=old).status_code == 401
    # Optional authentication ignores the stale token too, so it cannot end the new session.
    fresh = _login(client, user.email, "brand-new-password").json()
    assert client.post("/auth/logout", headers=old).status_code == 204
    assert client.post("/auth/refresh", json={"refresh_token": fresh["refresh_token"]}).status_code == 200


def test_tokens_issued_before_the_fingerprint_claim_stay_valid(client, db, auth_enabled):
    _, user = _coop_user(db, "14")
    token = create_access_token({"sub": user.email, "user_id": user.id})
    assert client.get("/auth/me", headers=_bearer(token)).status_code == 200


def test_token_user_id_must_agree_with_its_subject(client, db, auth_enabled):
    _, user = _coop_user(db, "15")
    _, other = _coop_user(db, "16")
    token = create_access_token({"sub": user.email, "user_id": other.id})
    assert client.get("/auth/me", headers=_bearer(token)).status_code == 401


# --- Invited but not yet active ---------------------------------------------


def test_login_before_accepting_an_invite_is_a_normal_401(client, db, auth_enabled):
    _, user = _coop_user(db, "17")
    _pending_invite(client, user, "pending-17@example.com")
    pending = _login(client, "pending-17@example.com", "anything-at-all")
    unknown = _login(client, "unknown-17@example.com", "anything-at-all")
    assert pending.status_code == unknown.status_code == 401
    assert pending.json() == unknown.json()


def test_password_check_does_the_same_work_without_a_stored_hash(monkeypatch):
    import bcrypt

    checked = []
    real = bcrypt.checkpw
    monkeypatch.setattr(bcrypt, "checkpw", lambda *args: checked.append(args) or real(*args))
    assert verify_password("anything", None) is False
    assert verify_password("anything", "") is False
    assert len(checked) == 2


def test_reset_activates_a_pending_invite_and_spends_the_invite_link(client, db, auth_enabled):
    _, user = _coop_user(db, "18")
    invite = _pending_invite(client, user, "pending-18@example.com")
    client.post("/auth/password-reset-request", json={"email": "pending-18@example.com"})
    pending = db.query(User).filter_by(email="pending-18@example.com").one()
    reset = client.post(
        "/auth/password-reset-confirm",
        json={"reset_token": pending.reset_token, "new_password": "chosen-by-reset"},
    )
    assert reset.status_code == 200
    reused = client.post("/auth/accept-invite", json={"invite_token": invite, "password": "chosen-by-invite"})
    assert reused.status_code == 400
    assert _login(client, "pending-18@example.com", "chosen-by-reset").status_code == 200


# --- Email case -------------------------------------------------------------


def test_new_emails_are_stored_normalised_and_match_in_any_case(client, db, auth_enabled):
    created = client.post(
        "/auth/signup",
        json={"email": " Ama.Owner@Example.com ", "password": "strong-password", "cooperative_name": "Case"},
    )
    assert created.status_code == 201
    assert db.query(User).filter_by(email="ama.owner@example.com").count() == 1
    assert _login(client, "AMA.OWNER@example.com", "strong-password").status_code == 200

    duplicate = client.post(
        "/auth/signup",
        json={"email": "ama.OWNER@example.com", "password": "strong-password", "cooperative_name": "Again"},
    )
    assert duplicate.status_code == 400
    headers = _bearer(created.json()["access_token"])
    for path, body in [
        ("/auth/register", {"password": "strong-password"}),
        ("/auth/invite", {}),
    ]:
        response = client.post(
            path, headers=headers, json={"email": "AMA.owner@example.com", "role": "finance_officer", **body}
        )
        assert response.status_code in (400, 409)


def test_legacy_mixed_case_account_still_works(client, db, auth_enabled):
    _, user = _coop_user(db, "19")
    user.email = "Legacy.User@example.com"
    db.commit()
    login = _login(client, "legacy.user@example.com")
    assert login.status_code == 200
    assert client.get("/auth/me", headers=_bearer(login.json()["access_token"])).status_code == 200
    sub_only = create_access_token({"sub": "legacy.user@example.com"})
    assert client.get("/auth/me", headers=_bearer(sub_only)).status_code == 200


def test_legacy_duplicates_need_an_exact_match(client, db, auth_enabled):
    _, first = _coop_user(db, "20")
    _, second = _coop_user(db, "21")
    first.email, second.email = "Twin@example.com", "twin@example.com"
    db.commit()
    assert _login(client, "Twin@example.com").json()["user"]["id"] == first.id
    assert _login(client, "twin@example.com").json()["user"]["id"] == second.id
    assert _login(client, "TWIN@example.com").status_code == 401


# --- Refresh token reuse ----------------------------------------------------


def test_replay_within_the_grace_window_does_not_end_the_session(client, db, auth_enabled):
    _, user = _coop_user(db, "22")
    old = _login(client, user.email).json()["refresh_token"]
    new = client.post("/auth/refresh", json={"refresh_token": old}).json()["refresh_token"]

    replay = client.post("/auth/refresh", json={"refresh_token": old})

    assert replay.status_code == 401
    assert "refresh_token" not in replay.json()
    assert client.post("/auth/refresh", json={"refresh_token": new}).status_code == 200


def test_browser_can_read_middleware_rejections(client, auth_enabled):
    """Without CORS headers the dashboard sees a network error, not a 401."""
    origin = "http://localhost:5173"
    response = client.get("/farmers/", headers={"Origin": origin})
    assert response.status_code == 401
    assert response.headers["access-control-allow-origin"] == origin
