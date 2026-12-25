"""The 4-digit code farmers dial to join a cooperative over USSD."""

import logging
import secrets

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.models import Cooperative

logger = logging.getLogger(__name__)

ALL_CODES = frozenset(str(number) for number in range(1000, 10_000))
_ATTEMPTS = 5


def assign_ussd_code(db: Session, cooperative: Cooperative) -> str | None:
    """Give a cooperative an unused code unless it already has one.

    Returns None when every code is taken: a workspace without a code still
    works, so running out must not stop people from signing up. The caller
    commits.
    """
    if cooperative.ussd_code:
        return cooperative.ussd_code
    db.add(cooperative)
    db.flush()
    for _ in range(_ATTEMPTS):
        used = {
            code
            for (code,) in db.query(Cooperative.ussd_code).filter(
                Cooperative.ussd_code.is_not(None)
            )
        }
        free = sorted(ALL_CODES - used)
        if not free:
            break
        try:
            with db.begin_nested():
                cooperative.ussd_code = secrets.choice(free)
                db.flush()
            return cooperative.ussd_code
        except IntegrityError:
            # Another workspace took the code after we looked. Pick again.
            continue
    logger.error("No USSD code could be assigned to cooperative %s", cooperative.id)
    return None
