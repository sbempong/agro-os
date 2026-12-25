"""The dashboard aggregates use SQL that SQLite accepts more loosely."""

import os
from datetime import datetime
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.database.db import Base
from app.models.models import (
    Cooperative,
    CooperativeMembership,
    Farmer,
    Loan,
    LoanStatus,
    Production,
    Transaction,
    TransactionStatus,
    TransactionType,
)
from app.services import dashboard_service

DATABASE_URL = os.environ.get("POSTGRES_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="POSTGRES_TEST_DATABASE_URL is required",
)


def test_dashboard_figures_on_postgresql():
    schema = f"agro_dashboard_{uuid4().hex}"
    admin_engine = create_engine(DATABASE_URL)
    with admin_engine.begin() as connection:
        connection.execute(CreateSchema(schema))
    engine = create_engine(
        DATABASE_URL, connect_args={"options": f"-csearch_path={schema}"}
    )
    try:
        Base.metadata.create_all(engine)
        with sessionmaker(bind=engine)() as db:
            coop, other = Cooperative(name="A"), Cooperative(name="B")
            person = Farmer(name="Ama", phone="+233551000001")
            db.add_all([coop, other, person])
            db.flush()
            members = [
                CooperativeMembership(
                    farmer_id=person.id, cooperative_id=c.id, trust_score=70.0
                )
                for c in (coop, other)
            ]
            db.add_all(members)
            db.flush()
            for member in members:
                db.add_all(
                    [
                        Transaction(
                            farmer_id=member.id,
                            transaction_type=TransactionType.dues,
                            status=TransactionStatus.completed,
                            amount=10.1,
                            channel="13",
                        ),
                        Loan(
                            farmer_id=member.id,
                            amount=40,
                            status=LoanStatus.disbursed,
                        ),
                        Production(
                            farmer_id=member.id,
                            crop_type="Cocoa",
                            product_name="Cocoa",
                            unit="kg",
                            quantity=5,
                            expected_quantity=8,
                            production_date=datetime(2026, 1, 1),
                        ),
                    ]
                )
            db.commit()

            assert dashboard_service.member_totals(db, coop.id)["credit_eligible"] == 1
            assert dashboard_service.dues_totals(db, coop.id) == {
                "collected_amount": 10.1,
                "completed_count": 1,
            }
            payments = dashboard_service.payment_stats(db, coop.id)
            assert (payments["ussd_amount"], payments["other_channel_amount"]) == (10.1, 0)
            assert dashboard_service.loan_stats(db, coop.id)["disbursed_amount"] == 40
            production = dashboard_service.production_stats(db, coop.id)
            assert production["actual_by_unit"] == {"kg": 5}
            assert production["top_product"] == "Cocoa"
            top, review = dashboard_service.ranked_members(db, coop.id)
            assert (len(top), len(review)) == (1, 0)
            for page in ("members_page", "loans_page", "productions_page"):
                rows, total = getattr(dashboard_service, page)(
                    db, coop.id, skip=0, limit=10
                )
                assert (len(rows), total) == (1, 1), page
    finally:
        engine.dispose()
        with admin_engine.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin_engine.dispose()
