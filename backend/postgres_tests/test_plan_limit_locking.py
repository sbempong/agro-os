"""PostgreSQL-only checks that concurrent requests cannot pass a plan limit."""

import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.database.db import Base
from app.models.models import (
    Cooperative,
    CooperativeMembership,
    Farmer,
    MembershipStatus,
)
from app.models.work_task import WorkTask  # noqa: F401 - completes the metadata
from app.routes.farmers import update_farmer
from app.schemas.schemas import FarmerUpdate
from app.services import entitlements

DATABASE_URL = os.environ.get("POSTGRES_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="POSTGRES_TEST_DATABASE_URL is required",
)


@pytest.fixture()
def sessions():
    schema = f"agro_limits_{uuid4().hex}"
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


def _run_together(action, arguments):
    barrier = Barrier(len(arguments))

    def run(argument):
        barrier.wait(timeout=10)
        try:
            action(argument)
            return "ok"
        except HTTPException as exc:
            return exc.detail["code"]

    with ThreadPoolExecutor(max_workers=len(arguments)) as executor:
        return sorted(executor.map(run, arguments))


def test_two_reactivations_cannot_share_the_last_place(sessions):
    with sessions() as db:
        cooperative = Cooperative(name="Almost Full")
        db.add(cooperative)
        db.flush()
        memberships = [
            CooperativeMembership(
                farmer=Farmer(name=f"Member {index}", phone=f"+2332000000{index:02d}"),
                cooperative_id=cooperative.id,
                membership_status=(
                    MembershipStatus.active if index < 9 else MembershipStatus.inactive
                ),
            )
            for index in range(11)
        ]
        db.add_all(memberships)
        db.commit()
        cooperative_id = cooperative.id
        inactive = [membership.id for membership in memberships[9:]]

    def activate(membership_id):
        with sessions() as db:
            update_farmer(
                membership_id,
                FarmerUpdate(membership_status="active"),
                db=db,
                current_user=None,
            )

    assert _run_together(activate, inactive) == ["ok", "plan_limit_reached"]
    with sessions() as db:
        assert entitlements.count_active_members(db, cooperative_id) == 10


def test_two_sends_cannot_share_the_last_sms(sessions):
    with sessions() as db:
        cooperative = Cooperative(name="Almost Spent")
        db.add(cooperative)
        db.commit()
        cooperative_id = cooperative.id
        entitlements.reserve_sms(db, cooperative_id, 40)

    def reserve(recipients):
        with sessions() as db:
            entitlements.reserve_sms(db, cooperative_id, recipients)

    assert _run_together(reserve, [60, 60]) == ["ok", "sms_quota_exceeded"]
    with sessions() as db:
        assert db.get(Cooperative, cooperative_id).sms_sent_this_month == 100
