"""Logging and correcting worker shifts. Payroll is calculated from these."""

from sqlalchemy.orm import Session

from app.models.wage_payout import WagePayout
from app.models.worker import Worker
from app.models.worker_attendance import WorkerAttendance
from app.services.payroll_calculation import shifts_conflict


class WorkerNotFound(LookupError):
    pass


class DuplicateAttendance(ValueError):
    pass


class TooManyHours(ValueError):
    pass


class AttendanceAlreadyInPayroll(ValueError):
    pass


def log_shift(db: Session, record: WorkerAttendance) -> WorkerAttendance:
    """Save a shift unless it repeats time already logged for that date."""
    # Locking the worker makes two requests for the same shift take turns, so
    # both cannot pass the check. A unique constraint is not an option while
    # older rows may already hold duplicates.
    worker = (
        db.query(Worker.id)
        .filter(
            Worker.id == record.worker_id,
            Worker.cooperative_id == record.cooperative_id,
        )
        .with_for_update()
        .first()
    )
    if not worker:
        raise WorkerNotFound("Worker not found")
    same_day = (
        db.query(WorkerAttendance)
        .filter(
            WorkerAttendance.worker_id == record.worker_id,
            WorkerAttendance.cooperative_id == record.cooperative_id,
            WorkerAttendance.date == record.date,
        )
        .all()
    )
    for entry in same_day:
        if shifts_conflict(entry.shift, record.shift):
            logged = entry.shift.value.replace("_", " ")
            raise DuplicateAttendance(
                f"This worker already has a {logged} shift logged on {record.date}. "
                "Remove it first if it is wrong."
            )
    if sum(entry.hours_worked or 0 for entry in [*same_day, record]) > 24:
        raise TooManyHours("A worker cannot have more than 24 hours on one date")
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def remove_shift(db: Session, record: WorkerAttendance) -> None:
    """Delete a wrong entry, unless a payout was already worked out from it."""
    in_payroll = (
        db.query(WagePayout.id)
        .filter(
            WagePayout.cooperative_id == record.cooperative_id,
            WagePayout.worker_id == record.worker_id,
            WagePayout.period_start <= record.date,
            WagePayout.period_end >= record.date,
        )
        .first()
    )
    if in_payroll:
        raise AttendanceAlreadyInPayroll(
            "Payroll covering this date is already approved, so it cannot be removed"
        )
    db.delete(record)
    db.commit()
