#!/usr/bin/env python3
"""CLI: give every cooperative without a USSD joining code one.

Cooperatives created inside an organization used to get none. Safe to run
again: cooperatives that already have a code are left alone.

    python scripts/backfill_ussd_codes.py --dry-run
    python scripts/backfill_ussd_codes.py
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from sqlalchemy.orm import Session  # noqa: E402

from app.database.db import create_session  # noqa: E402
from app.models.models import Cooperative  # noqa: E402
from app.services.ussd_codes import assign_ussd_code  # noqa: E402


def backfill(db: Session, *, dry_run: bool = False) -> tuple[int, int]:
    """Return how many cooperatives had no code and how many were given one."""
    missing = (
        db.query(Cooperative)
        .filter(Cooperative.ussd_code.is_(None))
        .order_by(Cooperative.id)
        .all()
    )
    assigned = 0
    if not dry_run:
        for cooperative in missing:
            assigned += assign_ussd_code(db, cooperative) is not None
            db.commit()
    return len(missing), assigned


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Assign missing USSD joining codes")
    parser.add_argument("--dry-run", action="store_true", help="Only count them")
    args = parser.parse_args(argv)
    db = create_session()
    try:
        missing, assigned = backfill(db, dry_run=args.dry_run)
    finally:
        db.close()
    print(f"{missing} cooperatives without a code, {assigned} assigned")
    return 0 if args.dry_run or missing == assigned else 1


if __name__ == "__main__":
    raise SystemExit(main())
