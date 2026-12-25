"""Turn database uniqueness errors into answers a user can act on."""

from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

_PG_UNIQUE_VIOLATION = "23505"


def is_unique_violation(exc: IntegrityError) -> bool:
    code = getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)
    return code == _PG_UNIQUE_VIOLATION or "UNIQUE constraint" in str(exc.orig)


@contextmanager
def conflict_on_duplicate(db: Session, detail: str) -> Iterator[None]:
    """Answer 409 with ``detail`` when the block breaks a unique constraint."""
    try:
        yield
    except IntegrityError as exc:
        db.rollback()
        if is_unique_violation(exc):
            raise HTTPException(status_code=409, detail=detail) from exc
        raise
