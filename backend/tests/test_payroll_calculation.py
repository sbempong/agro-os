"""How each pay type turns attendance into wages."""

from datetime import date, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text

from app.models.worker_attendance import Shift, WorkerAttendance
from app.services.payroll_calculation import worker_pay

SEPTEMBER = (date(2026, 9, 1), date(2026, 9, 30))


def _entry(day, shift="full_day", hours=None):
    return WorkerAttendance(
        date=date(2026, 9, day), shift=Shift(shift), hours_worked=hours
    )


def _pay(pay_type, rate, attendance, period=SEPTEMBER):
    worker = SimpleNamespace(
        id=1, name="Ama", phone="0241112277", pay_type=pay_type, wage_rate=rate
    )
    return worker_pay(worker, attendance, *period)


@pytest.mark.parametrize(
    ("pay_type", "rate", "expected"),
    [("hourly", 5, 80), ("daily", 50, 100), ("shift", 30, 90), ("monthly", 800, 800)],
)
def test_rate_is_per_pay_unit(pay_type, rate, expected):
    attendance = [
        _entry(1, "morning", 4),
        _entry(1, "afternoon", 4),
        _entry(2, "full_day", 8),
    ]
    line = _pay(pay_type, rate, attendance)
    assert line.gross_amount == expected
    assert (line.days_worked, line.total_shifts, line.total_hours) == (2, 3, 16)
    assert line.warnings == []


def test_one_half_shift_is_a_full_day_for_daily_pay():
    assert _pay("daily", 50, [_entry(1, "morning")]).gross_amount == 50


def test_monthly_pay_needs_attendance():
    assert _pay("monthly", 800, []).gross_amount == 0


@pytest.mark.parametrize("rate", [800, 1000, 33.33, 0.05])
@pytest.mark.parametrize("days_per_period", [1, 7, 13, 15])
def test_monthly_shares_add_up_to_exactly_the_monthly_rate(rate, days_per_period):
    start, total = date(2026, 8, 1), 0
    while start <= date(2026, 8, 31):
        end = min(start + timedelta(days=days_per_period - 1), date(2026, 8, 31))
        entry = WorkerAttendance(date=start, shift=Shift.full_day)
        total += _pay("monthly", rate, [entry], (start, end)).gross_amount
        start = end + timedelta(days=1)
    assert round(total, 2) == rate


def test_monthly_pay_across_two_months():
    period = (date(2026, 9, 16), date(2026, 10, 31))
    assert _pay("monthly", 600, [_entry(16)], period).gross_amount == 900


def test_blank_hours_warn_only_when_paid_by_the_hour():
    attendance = [_entry(1, hours=8), _entry(2)]
    line = _pay("hourly", 5, attendance)
    assert line.gross_amount == 40
    assert "2026-09-02" in line.warnings[0]
    assert _pay("daily", 50, attendance).warnings == []


def test_old_duplicates_are_reported():
    attendance = [_entry(1, "morning", 4), _entry(1, "morning", 4)]
    # Hours are summed as before; days and shifts count the repeat once.
    for pay_type, expected in {"daily": 50, "shift": 50, "hourly": 400}.items():
        line = _pay(pay_type, 50, attendance)
        assert line.gross_amount == expected
        assert "2026-09-01" in line.warnings[0]


def test_summary_and_approval_agree(auth_client, test_cooperative):
    base = f"cooperative_id={test_cooperative.id}"
    for index, pay_type in enumerate(["hourly", "daily", "shift", "monthly"]):
        worker = auth_client.post(
            f"/workers/?{base}",
            json={
                "name": pay_type,
                "phone": f"024111330{index}",
                "wage_rate": 70,
                "pay_type": pay_type,
            },
        ).json()
        for shift in ("morning", "afternoon"):
            logged = auth_client.post(
                f"/attendance/?{base}",
                json={
                    "worker_id": worker["id"],
                    "date": "2026-09-01",
                    "shift": shift,
                    "hours_worked": 3,
                },
            )
            assert logged.status_code == 201
    summary = auth_client.get(
        f"/payroll/summary?{base}&period_start=2026-09-01&period_end=2026-09-15"
    ).json()
    amounts = {item["pay_type"]: item["gross_amount"] for item in summary["items"]}
    assert amounts == {"hourly": 420, "daily": 70, "shift": 140, "monthly": 35}
    payouts = auth_client.post(
        f"/payroll/approve?{base}",
        json={"period_start": "2026-09-01", "period_end": "2026-09-15"},
    ).json()
    assert {p["pay_type"]: p["gross_amount"] for p in payouts} == amounts


def test_worker_owed_nothing_gets_no_payout(auth_client, test_cooperative):
    base = f"cooperative_id={test_cooperative.id}"
    worker = auth_client.post(
        f"/workers/?{base}",
        json={
            "name": "Blank hours",
            "phone": "0241113310",
            "wage_rate": 5,
            "pay_type": "hourly",
        },
    ).json()
    auth_client.post(
        f"/attendance/?{base}",
        json={"worker_id": worker["id"], "date": "2026-09-01", "shift": "morning"},
    )
    approved = auth_client.post(
        f"/payroll/approve?{base}",
        json={"period_start": "2026-09-01", "period_end": "2026-09-30"},
    )
    assert approved.status_code == 201
    assert approved.json() == []


def test_migration_keeps_current_pay_for_unlabelled_workers(monkeypatch):
    path = Path(__file__).parents[1] / "alembic/versions/025_payroll_pay_rules.py"
    spec = spec_from_file_location("payroll_pay_rules", path)
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)

    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        monkeypatch.setattr(
            migration, "op", Operations(MigrationContext.configure(connection))
        )
        connection.execute(text("CREATE TABLE workers (pay_type VARCHAR)"))
        connection.execute(text("CREATE TABLE wage_payouts (id INTEGER)"))
        connection.execute(text("INSERT INTO wage_payouts VALUES (1)"))
        connection.execute(
            text("INSERT INTO workers VALUES ('daily'), ('shift'), ('monthly')")
        )

        def pay_types(table):
            rows = connection.execute(text(f"SELECT pay_type FROM {table}"))
            return rows.scalars().all()

        migration.upgrade()
        assert pay_types("workers") == ["hourly", "shift", "monthly"]
        assert pay_types("wage_payouts") == ["hourly"]
        migration.downgrade()
        assert pay_types("workers") == ["daily", "shift", "monthly"]
