"""What a worker is owed for a period: the only place wages are worked out.

The payroll summary and the approval both use :func:`period_lines`, so the
amount an owner sees is the amount that gets paid.

``wage_rate`` is the price of one pay unit:

* ``hourly``  - rate x hours logged. A shift without hours pays nothing, so it
  is reported as a warning.
* ``daily``   - rate x distinct dates attended. Any shift on a date counts as
  one full day: a morning is a day's work, and morning plus afternoon is still
  one day. Farms that pay half days should use ``shift``.
* ``shift``   - rate x attendance entries. ``full_day`` is one shift; to pay
  for two, log morning and afternoon separately.
* ``monthly`` - the monthly rate, shared over the calendar days of each month
  the period covers, if the worker attended at all in the period. The shares of
  periods that do not overlap never add up to more than the monthly rate.
"""

from calendar import monthrange
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy.orm import Session

from app.models.worker import Worker
from app.models.worker_attendance import Shift, WorkerAttendance

_PESEWA = Decimal("0.01")


@dataclass(frozen=True)
class PayLine:
    worker_id: int
    worker_name: str
    phone: str
    pay_type: str
    wage_rate: float
    total_hours: float
    total_shifts: int
    days_worked: int
    gross_amount: float
    warnings: list[str] = field(default_factory=list)


def _money(amount: Decimal) -> Decimal:
    return amount.quantize(_PESEWA, rounding=ROUND_HALF_UP)


def _monthly_pay(rate: Decimal, period_start: date, period_end: date) -> Decimal:
    """Share of ``rate`` for the period's days, month by month.

    Each share is the difference between two rounded running totals, so
    splitting a month into periods cannot gain or lose a pesewa.
    """
    total = Decimal(0)
    day = period_start
    while day <= period_end:
        days_in_month = monthrange(day.year, day.month)[1]
        last = min(period_end, day.replace(day=days_in_month))
        total += _money(rate * last.day / days_in_month)
        total -= _money(rate * (day.day - 1) / days_in_month)
        day = last + timedelta(days=1)
    return total


def shifts_conflict(first: Shift, second: Shift) -> bool:
    """Whether two shifts on one date describe the same working time."""
    return first == second or Shift.full_day in (first, second)


def _duplicate_dates(attendance: Iterable[WorkerAttendance]) -> list[date]:
    shifts_by_date: dict[date, list[Shift]] = defaultdict(list)
    duplicates = set()
    for entry in attendance:
        seen = shifts_by_date[entry.date]
        if any(shifts_conflict(entry.shift, shift) for shift in seen):
            duplicates.add(entry.date)
        seen.append(entry.shift)
    return sorted(duplicates)


def worker_pay(
    worker: Worker,
    attendance: list[WorkerAttendance],
    period_start: date,
    period_end: date,
) -> PayLine:
    """Work out one worker's pay from their attendance within the period."""
    rate = Decimal(str(worker.wage_rate or 0))
    hours = sum((Decimal(str(a.hours_worked or 0)) for a in attendance), Decimal(0))
    days = len({a.date for a in attendance})
    # Entries logged twice before duplicates were refused count once.
    shifts = len({(a.date, a.shift) for a in attendance})

    if worker.pay_type == "hourly":
        gross = hours * rate
    elif worker.pay_type == "daily":
        gross = days * rate
    elif worker.pay_type == "shift":
        gross = shifts * rate
    elif worker.pay_type == "monthly":
        gross = (
            _monthly_pay(rate, period_start, period_end) if attendance else Decimal(0)
        )
    else:
        raise ValueError(f"Unknown pay type {worker.pay_type!r} for worker {worker.id}")

    warnings = []
    if worker.pay_type == "hourly":
        blank = sorted({a.date for a in attendance if a.hours_worked is None})
        if blank:
            warnings.append(
                f"No hours recorded on {', '.join(map(str, blank))}, "
                "so that work is not paid."
            )
    duplicates = _duplicate_dates(attendance)
    if duplicates:
        warnings.append(
            f"Attendance logged more than once on {', '.join(map(str, duplicates))}."
        )

    return PayLine(
        worker_id=worker.id,
        worker_name=worker.name,
        phone=worker.phone,
        pay_type=worker.pay_type,
        wage_rate=float(rate),
        total_hours=float(hours),
        total_shifts=shifts,
        days_worked=days,
        gross_amount=float(_money(gross)),
        warnings=warnings,
    )


def period_lines(
    db: Session, *, cooperative_id: int, period_start: date, period_end: date
) -> list[PayLine]:
    """Pay for every worker with attendance in the period."""
    rows = (
        db.query(Worker, WorkerAttendance)
        .join(
            WorkerAttendance,
            (WorkerAttendance.worker_id == Worker.id)
            & (WorkerAttendance.cooperative_id == Worker.cooperative_id),
        )
        .filter(
            WorkerAttendance.cooperative_id == cooperative_id,
            WorkerAttendance.date >= period_start,
            WorkerAttendance.date <= period_end,
        )
        .order_by(Worker.id, WorkerAttendance.date, WorkerAttendance.id)
        .all()
    )
    workers: dict[int, Worker] = {}
    attendance: dict[int, list[WorkerAttendance]] = defaultdict(list)
    for worker, entry in rows:
        workers[worker.id] = worker
        attendance[worker.id].append(entry)
    return [
        worker_pay(worker, attendance[worker_id], period_start, period_end)
        for worker_id, worker in workers.items()
    ]
