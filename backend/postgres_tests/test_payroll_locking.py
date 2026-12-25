"""PostgreSQL-only checks that concurrent payroll requests pay workers once."""

import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.database.db import Base
from app.models.models import Cooperative
from app.models.wage_payout import PayoutStatus, WagePayout
from app.models.work_task import WorkTask  # noqa: F401 - attendance references its table
from app.models.worker import Worker
from app.models.worker_attendance import WorkerAttendance
from app.services import payroll_service

DATABASE_URL = os.environ.get("POSTGRES_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="POSTGRES_TEST_DATABASE_URL is required",
)
PERIOD = {"period_start": date(2026, 9, 1), "period_end": date(2026, 9, 30)}


@pytest.fixture()
def sessions():
    schema = f"agro_payroll_{uuid4().hex}"
    admin_engine = create_engine(DATABASE_URL)
    with admin_engine.begin() as connection:
        connection.execute(CreateSchema(schema))
    engine = create_engine(
        DATABASE_URL, connect_args={"options": f"-csearch_path={schema}"}
    )
    try:
        Base.metadata.create_all(engine)
        yield sessionmaker(bind=engine, expire_on_commit=False)
    finally:
        engine.dispose()
        with admin_engine.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin_engine.dispose()


def _farm(sessions) -> int:
    with sessions() as db:
        farm = Cooperative(name="Payroll Farm", organization_type="solo_farm")
        db.add(farm)
        db.flush()
        worker = Worker(
            cooperative_id=farm.id,
            name="Ama",
            phone="0241112277",
            wage_rate=50,
            pay_type="hourly",
        )
        db.add(worker)
        db.flush()
        db.add(
            WorkerAttendance(
                cooperative_id=farm.id,
                worker_id=worker.id,
                date=date(2026, 9, 1),
                shift="full_day",
                hours_worked=8,
            )
        )
        db.commit()
        return farm.id


def _run_twice(action):
    barrier = Barrier(2)

    def run(_index):
        barrier.wait(timeout=10)
        return action()

    with ThreadPoolExecutor(max_workers=2) as executor:
        return list(executor.map(run, range(2)))


def test_concurrent_approvals_create_one_set_of_payouts(sessions):
    farm_id = _farm(sessions)

    def approve():
        with sessions() as db:
            try:
                payroll_service.approve_period(
                    db, cooperative_id=farm_id, approved_by=None, **PERIOD
                )
                return "approved"
            except payroll_service.PayrollPeriodConflict:
                return "conflict"

    assert sorted(_run_twice(approve)) == ["approved", "conflict"]
    with sessions() as db:
        assert db.query(WagePayout).count() == 1


def test_concurrent_disbursements_send_one_transfer(sessions, monkeypatch):
    farm_id = _farm(sessions)
    with sessions() as db:
        payroll_service.approve_period(
            db, cooperative_id=farm_id, approved_by=None, **PERIOD
        )
    sent = []

    class Provider:
        async def initiate_transfer(self, **kwargs):
            sent.append(kwargs["external_ref"])
            await asyncio.sleep(0.5)
            return {"success": True}

        async def transfer_status(self, **_kwargs):
            return {"status": "completed", "amount": "400.00"}

    async def no_sms(_db, _payouts):
        return None

    monkeypatch.setattr(payroll_service, "get_payment_provider", Provider)
    monkeypatch.setattr(payroll_service, "_notify_paid", no_sms)

    def disburse():
        with sessions() as db:
            asyncio.run(
                payroll_service.disburse_period(db, cooperative_id=farm_id, **PERIOD)
            )

    _run_twice(disburse)
    assert len(sent) == 1
    with sessions() as db:
        assert db.query(WagePayout).one().status == PayoutStatus.paid
