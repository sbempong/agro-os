"""Cooperative meeting attendance, one request per meeting."""

from datetime import timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session, joinedload

from app.config import get_settings
from app.constants import MAX_PAGE_SIZE
from app.database.db import get_db
from app.dependencies.cooperative_scope import resolve_cooperative_scope
from app.models.models import (
    Cooperative,
    CooperativeAttendance,
    CooperativeMembership,
    User,
)
from app.schemas.dashboard import (
    MeetingAttendanceCreate,
    MeetingAttendanceResult,
    MemberAttendance,
    MemberAttendancePage,
)
from app.services.auth_service import get_current_user, require_roles

router = APIRouter(prefix="/meetings", tags=["meetings"])


def _scope(user: User | None, cooperative_id: int | None) -> int:
    return resolve_cooperative_scope(
        current_user=user,
        cooperative_id=cooperative_id,
        settings=get_settings(),
    )


@router.get("/attendance", response_model=MemberAttendancePage)
def list_meeting_attendance(
    cooperative_id: int | None = None,
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=MAX_PAGE_SIZE),
    db: Session = Depends(get_db),
    current_user: User | None = Depends(get_current_user),
):
    """Attendance across every member, newest meeting first."""
    query = (
        db.query(CooperativeAttendance)
        .join(
            CooperativeMembership,
            CooperativeAttendance.farmer_id == CooperativeMembership.id,
        )
        .filter(
            CooperativeMembership.cooperative_id
            == _scope(current_user, cooperative_id)
        )
    )
    rows = (
        query.options(
            joinedload(CooperativeAttendance.farmer).joinedload(
                CooperativeMembership.farmer
            )
        )
        .order_by(
            CooperativeAttendance.event_date.desc(), CooperativeAttendance.id.desc()
        )
        .offset(skip)
        .limit(limit)
        .all()
    )
    return {
        "items": [
            MemberAttendance.model_validate(row).model_copy(
                update={"member_name": row.farmer.name}
            )
            for row in rows
        ],
        "total": query.count(),
    }


@router.post("/attendance", response_model=MeetingAttendanceResult, status_code=201)
def record_meeting_attendance(
    payload: MeetingAttendanceCreate,
    db: Session = Depends(get_db),
    current_user: User | None = Depends(
        require_roles(
            "admin",
            "finance_officer",
            "farm_owner",
            "farm_manager",
            "supervisor",
        )
    ),
):
    """Record a whole meeting, or nothing at all.

    Sending the same meeting again updates it. A retry after a dropped
    connection must not count the meeting twice in members' trust scores.
    """
    scope = _scope(current_user, payload.cooperative_id)
    event_date = payload.event_date
    if event_date.tzinfo is not None:
        event_date = event_date.astimezone(timezone.utc).replace(tzinfo=None)

    # Serialise recordings per cooperative so two retries cannot both insert.
    db.query(Cooperative.id).filter(Cooperative.id == scope).with_for_update().first()

    members = {
        member_id
        for (member_id,) in db.query(CooperativeMembership.id).filter(
            CooperativeMembership.cooperative_id == scope
        )
    }
    if any(entry.farmer_id not in members for entry in payload.records):
        raise HTTPException(
            status_code=404,
            detail="One or more members were not found. No attendance was recorded.",
        )

    existing = {
        row.farmer_id: row
        for row in db.query(CooperativeAttendance)
        .join(
            CooperativeMembership,
            CooperativeAttendance.farmer_id == CooperativeMembership.id,
        )
        .filter(
            CooperativeMembership.cooperative_id == scope,
            CooperativeAttendance.event_name == payload.event_name,
            CooperativeAttendance.event_date == event_date,
        )
    }
    for entry in payload.records:
        record = existing.get(entry.farmer_id)
        if record is not None:
            record.attended = entry.attended
        else:
            db.add(
                CooperativeAttendance(
                    farmer_id=entry.farmer_id,
                    event_name=payload.event_name,
                    event_date=event_date,
                    attended=entry.attended,
                )
            )
    db.commit()
    return {
        "recorded": len(payload.records),
        "present": sum(entry.attended for entry in payload.records),
    }
