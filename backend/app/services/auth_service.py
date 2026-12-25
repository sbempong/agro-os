import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

import bcrypt
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer, OAuth2PasswordBearer
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database.db import get_db
from app.models.models import StaffRefreshToken, User

ALGORITHM = "HS256"
# bcrypt only reads the first 72 bytes; newer releases raise on longer input.
BCRYPT_MAX_BYTES = 72
# Two tabs refreshing together replay a token that was rotated moments ago.
REFRESH_REUSE_GRACE = timedelta(seconds=30)

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="auth/login", auto_error=False)
optional_bearer = HTTPBearer(auto_error=False)


def _secret_key() -> str:
    return get_settings().secret_key


def access_token_minutes() -> int:
    """Configured access-token lifetime (#248): 60 min in production unless
    ``ACCESS_TOKEN_EXPIRE_MINUTES`` overrides it (capped at 24h there)."""
    return get_settings().effective_access_token_minutes


def normalize_email(email: str) -> str:
    return email.strip().lower()


def _users_matching_email(db: Session, email: str):
    return db.query(User).filter(func.lower(func.trim(User.email)) == normalize_email(email))


def email_registered(db: Session, email: str) -> bool:
    return _users_matching_email(db, email).first() is not None


def find_user_by_email(db: Session, email: str) -> User | None:
    """Case-insensitive lookup that tolerates rows written before emails were
    normalised. An exact match wins; if only differently-cased duplicates
    match, return nobody rather than guess which account was meant."""
    exact = db.query(User).filter(User.email == email).first()
    if exact is not None:
        return exact
    matches = _users_matching_email(db, email).limit(2).all()
    return matches[0] if len(matches) == 1 else None


def _password_fingerprint(user: User) -> str:
    """Keyed digest of the stored hash: changes whenever the password does."""
    message = f"password-fingerprint:{user.hashed_password}".encode("utf-8")
    return hmac.new(_secret_key().encode("utf-8"), message, hashlib.sha256).hexdigest()[:16]


def session_claims(user: User) -> dict:
    """Claims embedded in every staff access token; single source of truth so
    login, signup, scope switching and refresh all agree."""
    cooperative = user.cooperative
    return {
        "sub": user.email,
        "user_id": user.id,
        "cooperative_id": user.cooperative_id,
        "organization_id": user.organization_id,
        "role": user.role,
        "organization_type": cooperative.organization_type if cooperative else None,
        "pwd": _password_fingerprint(user),
    }


def issue_access_token(user: User) -> str:
    return create_access_token(session_claims(user), expires_delta=timedelta(minutes=access_token_minutes()))


def _hash_refresh_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def issue_refresh_token(db: Session, user: User) -> str:
    """Create an opaque, single-use refresh token and persist only its hash."""
    raw = secrets.token_urlsafe(48)
    db.add(
        StaffRefreshToken(
            user_id=user.id,
            token_hash=_hash_refresh_token(raw),
            expires_at=datetime.utcnow() + timedelta(days=get_settings().refresh_token_expire_days),
        )
    )
    db.flush()
    return raw


def rotate_refresh_token(db: Session, raw: str) -> tuple[User, str]:
    """Exchange a live refresh token for a new one (rotation).

    The presented token is revoked whether or not the exchange succeeds so a
    replayed token cannot be used twice. Raises 401 on unknown, expired,
    revoked or inactive-user tokens. A replay within ``REFRESH_REUSE_GRACE`` of
    the rotation is refused but not treated as theft.
    """
    invalid = HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired refresh token")
    if not raw:
        raise invalid
    # Lock the row so two simultaneous exchanges cannot both succeed.
    record = (
        db.query(StaffRefreshToken)
        .filter(StaffRefreshToken.token_hash == _hash_refresh_token(raw))
        .with_for_update()
        .first()
    )
    if record is None:
        raise invalid
    now = datetime.utcnow()
    if record.revoked_at is not None or record.expires_at <= now:
        # Replay of a *rotated* token is treated as theft (the original holder
        # already received a replacement). Logout / password-change revokes
        # without rotating and must not kill a newly issued session.
        if record.rotated and now - record.revoked_at > REFRESH_REUSE_GRACE:
            revoke_user_refresh_tokens(db, record.user_id)
            db.commit()
        raise invalid
    user = db.query(User).filter(User.id == record.user_id).first()
    if user is None or not user.is_active:
        record.revoked_at = now
        db.commit()
        raise invalid
    record.revoked_at = now
    record.rotated = True
    new_raw = issue_refresh_token(db, user)
    db.commit()
    return user, new_raw


def revoke_user_refresh_tokens(db: Session, user_id: int) -> int:
    """Revoke every live refresh token for a user (password change/reset, deactivation)."""
    now = datetime.utcnow()
    return (
        db.query(StaffRefreshToken)
        .filter(StaffRefreshToken.user_id == user_id, StaffRefreshToken.revoked_at.is_(None))
        .update({StaffRefreshToken.revoked_at: now}, synchronize_session=False)
    )


def revoke_refresh_token(db: Session, raw: str | None) -> bool:
    """Revoke one presented refresh token (logout). Unknown tokens are ignored."""
    if not raw:
        return False
    record = db.query(StaffRefreshToken).filter(StaffRefreshToken.token_hash == _hash_refresh_token(raw)).first()
    if record is None or record.revoked_at is not None:
        return False
    record.revoked_at = datetime.utcnow()
    return True


def session_response(db: Session, user: User, *, refresh_token: str | None = None, **extra) -> dict:
    """Login/refresh payload: short-lived access token + rotating refresh token.

    Pass ``refresh_token`` when one was already minted (rotation) so exactly
    one live refresh token is created per exchange.
    """
    payload = {
        "access_token": issue_access_token(user),
        "refresh_token": refresh_token or issue_refresh_token(db, user),
        "token_type": "bearer",
        "expires_in": access_token_minutes() * 60,
    }
    payload.update(extra)
    return payload


def verify_password(plain_password: str, hashed_password: str | None) -> bool:
    """Check a password. With no stored hash (unknown user, invite not accepted)
    the same bcrypt work is done before returning False, so response time does
    not reveal which emails exist."""
    # Truncate explicitly: older bcrypt did so silently, and those hashes must keep working.
    candidate = plain_password.encode("utf-8")[:BCRYPT_MAX_BYTES]
    matches = bcrypt.checkpw(candidate, (hashed_password or _DUMMY_PASSWORD_HASH).encode("utf-8"))
    return matches and bool(hashed_password)


def get_password_hash(password):
    return bcrypt.hashpw(
        password.encode("utf-8"),
        bcrypt.gensalt(),
    ).decode("utf-8")


_DUMMY_PASSWORD_HASH = get_password_hash(secrets.token_urlsafe(16))


def create_access_token(data: dict, expires_delta: timedelta | None = None):
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.utcnow() + expires_delta
    else:
        expire = datetime.utcnow() + timedelta(minutes=15)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, _secret_key(), algorithm=ALGORITHM)
    return encoded_jwt


def decode_access_token(token: str) -> dict:
    try:
        return jwt.decode(token, _secret_key(), algorithms=[ALGORITHM])
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
        ) from exc


def _user_from_claims(db: Session, payload: dict) -> User | None:
    """Resolve the active user an access token was issued to.

    ``user_id`` is preferred because it is unambiguous, but must still agree
    with ``sub``. Tokens carry a password fingerprint, so changing or resetting
    the password ends them at once; tokens issued before that claim existed
    have none and simply run until they expire.
    """
    email = payload.get("sub")
    if not email:
        return None
    user_id = payload.get("user_id")
    if user_id is not None:
        user = db.query(User).filter(User.id == user_id).first()
        if user is not None and normalize_email(user.email) != normalize_email(email):
            return None
    else:
        user = find_user_by_email(db, email)
    if user is None or not user.is_active:
        return None
    fingerprint = payload.get("pwd")
    if fingerprint is not None and not hmac.compare_digest(str(fingerprint), _password_fingerprint(user)):
        return None
    return user


def _authenticated_user(token: str | None, db: Session) -> User | None:
    settings = get_settings()
    if not settings.auth_enabled:
        return None
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if not token:
        raise credentials_exception
    try:
        payload = decode_access_token(token)
    except HTTPException:
        raise credentials_exception
    user = _user_from_claims(db, payload)
    if user is None:
        raise credentials_exception
    return user


def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
):
    user = _authenticated_user(token, db)
    if user is not None and user.must_change_password:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Password change required",
        )
    return user


def get_password_change_user(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
):
    """Authenticate a user without blocking the required-password-change endpoint."""
    return _authenticated_user(token, db)


def get_optional_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(optional_bearer),
    db: Session = Depends(get_db),
):
    settings = get_settings()
    if not settings.auth_enabled:
        return None
    if credentials is None:
        return None
    try:
        payload = decode_access_token(credentials.credentials)
    except HTTPException:
        return None
    return _user_from_claims(db, payload)


def require_authenticated_user(
    current_user: User | None = Depends(get_current_user),
) -> User:
    settings = get_settings()
    if not settings.auth_enabled or current_user is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    return current_user


def require_roles(*allowed_roles: str):
    """Require an authenticated user with one of the supplied roles."""
    normalized = {role.lower() for role in allowed_roles}

    def dependency(current_user: User | None = Depends(get_current_user)) -> User | None:
        if not get_settings().auth_enabled:
            return None
        if current_user is None:
            raise HTTPException(status_code=401, detail="Authentication required")
        if (current_user.role or "").lower() not in normalized:
            raise HTTPException(status_code=403, detail="Insufficient permissions")
        return current_user

    return dependency


def enforce_cooperative_scope(current_user: User | None, cooperative_id: int) -> None:
    """Reject authenticated cross-cooperative access without leaking tenant data."""
    if current_user is not None and current_user.cooperative_id != cooperative_id:
        raise HTTPException(status_code=404, detail="Resource not found")


def generate_reset_or_invite_token() -> str:
    return secrets.token_hex(32)

def reset_token_valid(user) -> bool:
    if not user.reset_token or not user.reset_token_expires_at:
        return False
    return datetime.utcnow() < user.reset_token_expires_at

def invite_token_valid(user) -> bool:
    if not user.invite_token or not user.invite_token_expires_at:
        return False
    return datetime.utcnow() < user.invite_token_expires_at
