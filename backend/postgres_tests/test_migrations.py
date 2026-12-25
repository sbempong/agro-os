"""PostgreSQL migration smoke tests for fresh and adopted metadata schemas."""

import os
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.engine import make_url
from sqlalchemy.schema import CreateSchema, DropSchema

from alembic import command
from app.config import get_settings
from app.database.db import Base

DATABASE_URL = os.environ.get("POSTGRES_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="POSTGRES_TEST_DATABASE_URL is required",
)


def _config(database_url: str) -> Config:
    os.environ["DATABASE_URL"] = database_url
    get_settings.cache_clear()
    backend_dir = Path(__file__).resolve().parents[1]
    config = Config(str(backend_dir / "alembic.ini"))
    config.set_main_option("script_location", str(backend_dir / "alembic"))
    return config


def _reset_schema(admin_engine, schema: str) -> None:
    with admin_engine.begin() as connection:
        connection.execute(DropSchema(schema, cascade=True, if_exists=True))
        connection.execute(CreateSchema(schema))


def _create_metadata(engine, schema: str) -> None:
    import app.models.farm_production  # noqa: F401
    import app.models.models  # noqa: F401
    import app.models.wage_payout  # noqa: F401
    import app.models.worker  # noqa: F401
    import app.models.worker_attendance  # noqa: F401
    import app.models.work_task  # noqa: F401

    with engine.begin() as connection:
        connection.execute(text(f'SET search_path TO "{schema}"'))
        Base.metadata.create_all(bind=connection)


def _engine_for_schema(database_url: str, schema: str):
    scoped_url = make_url(database_url).set(
        query={
            **dict(make_url(database_url).query),
            "options": f"-csearch_path={schema}",
        }
    )
    engine = create_engine(scoped_url)

    @event.listens_for(engine, "connect")
    def _set_search_path(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute(f'SET search_path TO "{schema}"')
        cursor.close()

    return engine


def _run_upgrade(config: Config, engine, schema: str, revision: str = "head") -> None:
    with engine.connect() as connection:
        connection.execute(text(f'SET search_path TO "{schema}"'))
        config.attributes["connection"] = connection
        command.upgrade(config, revision)
        config.attributes.pop("connection", None)
        connection.commit()


def _run_stamp(config: Config, engine, schema: str, revision: str) -> None:
    with engine.connect() as connection:
        connection.execute(text(f'SET search_path TO "{schema}"'))
        config.attributes["connection"] = connection
        command.stamp(config, revision)
        config.attributes.pop("connection", None)
        connection.commit()


def _assert_integrity_rejected(connection, statement, parameters) -> None:
    with pytest.raises(IntegrityError):
        with connection.begin_nested():
            connection.execute(text(statement), parameters)


def test_migrations_adopt_fresh_metadata_and_harden_existing_rows():
    schema = f"agro_migrations_{uuid4().hex}"
    original_database_url = os.environ.get("DATABASE_URL")
    admin_engine = create_engine(DATABASE_URL)
    engine = _engine_for_schema(DATABASE_URL, schema)
    scoped_database_url = make_url(DATABASE_URL).set(
        query={
            **dict(make_url(DATABASE_URL).query),
            "options": f"-csearch_path={schema}",
        }
    ).render_as_string(hide_password=False)
    config = _config(scoped_database_url)

    try:
        _reset_schema(admin_engine, schema)
        _create_metadata(engine, schema)
        _run_upgrade(config, engine, schema)
        assert inspect(engine).get_table_names(), "metadata create_all produced no tables"
        assert inspect(engine).has_table("demo_bookings")

        _reset_schema(admin_engine, schema)
        _create_metadata(engine, schema)
        with engine.begin() as connection:
            connection.execute(text("DROP TABLE admin_action_confirmations"))
            connection.execute(text("DROP TABLE demo_bookings"))
            connection.execute(
                text("ALTER TABLE cooperatives DROP COLUMN subscription_plan")
            )
            connection.execute(
                text("ALTER TABLE cooperatives DROP COLUMN organization_type")
            )
            connection.execute(text("ALTER TABLE users DROP COLUMN onboarding_role"))
            connection.execute(
                text(
                    "ALTER TABLE transactions "
                    "DROP COLUMN action_expires_at, "
                    "DROP COLUMN customer_action, "
                    "DROP COLUMN initiation_channel, "
                    "DROP COLUMN loan_id"
                )
            )
            connection.execute(
                text("ALTER TABLE loans DROP COLUMN request_channel")
            )
            connection.execute(
                text(
                    "ALTER TABLE admin_audit_logs "
                    "ALTER COLUMN created_at DROP NOT NULL, "
                    "ALTER COLUMN created_at DROP DEFAULT"
                )
            )
            cooperative_id = connection.execute(
                text(
                    "INSERT INTO cooperatives (name, currency) "
                    "VALUES ('Adopted Cooperative', 'GHS') RETURNING id"
                )
            ).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO admin_audit_logs "
                    "(cooperative_id, actor_id, action, created_at) "
                    "VALUES (:cooperative_id, 'legacy@example.com', "
                    "'legacy.action', NULL)"
                ),
                {"cooperative_id": cooperative_id},
            )
        _run_stamp(config, engine, schema, "004_user_active")
        _run_upgrade(config, engine, schema)
        assert ScriptDirectory.from_config(config).get_heads() == [
            "026_exact_money_and_rls"
        ]

        columns = {
            column["name"]: column
            for column in inspect(engine).get_columns("admin_audit_logs")
        }
        assert columns["created_at"]["nullable"] is False
        assert columns["created_at"]["default"] is not None
        transaction_columns = {
            column["name"] for column in inspect(engine).get_columns("transactions")
        }
        assert {
            "action_expires_at",
            "customer_action",
            "initiation_channel",
            "loan_id",
        }.issubset(transaction_columns)
        loan_columns = {
            column["name"] for column in inspect(engine).get_columns("loans")
        }
        assert "request_channel" in loan_columns
        with engine.connect() as connection:
            assert connection.execute(
                text(
                    "SELECT created_at IS NOT NULL FROM admin_audit_logs "
                    "WHERE action = 'legacy.action'"
                )
            ).scalar_one()

        with engine.begin() as connection:
            second_cooperative_id = connection.execute(
                text(
                    "INSERT INTO cooperatives (name, currency) "
                    "VALUES ('Second Cooperative', 'GHS') RETURNING id"
                )
            ).scalar_one()
            local_worker_id = connection.execute(
                text(
                    "INSERT INTO workers "
                    "(cooperative_id, name, phone, wage_rate, pay_type) "
                    "VALUES (:cooperative_id, 'Local Worker', "
                    "'0240000001', 20, 'daily') RETURNING id"
                ),
                {"cooperative_id": cooperative_id},
            ).scalar_one()
            foreign_worker_id = connection.execute(
                text(
                    "INSERT INTO workers "
                    "(cooperative_id, name, phone, wage_rate, pay_type) "
                    "VALUES (:cooperative_id, 'Foreign Worker', "
                    "'0240000002', 20, 'daily') RETURNING id"
                ),
                {"cooperative_id": second_cooperative_id},
            ).scalar_one()
            local_task_id = connection.execute(
                text(
                    "INSERT INTO work_tasks "
                    "(cooperative_id, title, task_type, scheduled_date) "
                    "VALUES (:cooperative_id, 'Local Task', 'general', "
                    "'2026-08-01') RETURNING id"
                ),
                {"cooperative_id": cooperative_id},
            ).scalar_one()
            foreign_task_id = connection.execute(
                text(
                    "INSERT INTO work_tasks "
                    "(cooperative_id, title, task_type, scheduled_date) "
                    "VALUES (:cooperative_id, 'Foreign Task', 'general', "
                    "'2026-08-01') RETURNING id"
                ),
                {"cooperative_id": second_cooperative_id},
            ).scalar_one()

            _assert_integrity_rejected(
                connection,
                """
                INSERT INTO worker_assignments
                    (cooperative_id, work_task_id, worker_id)
                VALUES (:cooperative_id, :task_id, :worker_id)
                """,
                {
                    "cooperative_id": cooperative_id,
                    "task_id": local_task_id,
                    "worker_id": foreign_worker_id,
                },
            )
            _assert_integrity_rejected(
                connection,
                """
                INSERT INTO worker_attendance
                    (cooperative_id, worker_id, date, shift)
                VALUES (:cooperative_id, :worker_id, '2026-08-01', 'morning')
                """,
                {
                    "cooperative_id": cooperative_id,
                    "worker_id": foreign_worker_id,
                },
            )
            _assert_integrity_rejected(
                connection,
                """
                INSERT INTO worker_attendance
                    (cooperative_id, worker_id, work_task_id, date, shift)
                VALUES (
                    :cooperative_id,
                    :worker_id,
                    :task_id,
                    '2026-08-01',
                    'morning'
                )
                """,
                {
                    "cooperative_id": cooperative_id,
                    "worker_id": local_worker_id,
                    "task_id": foreign_task_id,
                },
            )
            _assert_integrity_rejected(
                connection,
                """
                INSERT INTO wage_payouts
                    (
                        cooperative_id,
                        worker_id,
                        period_start,
                        period_end,
                        wage_rate,
                        gross_amount
                    )
                VALUES (
                    :cooperative_id,
                    :worker_id,
                    '2026-08-01',
                    '2026-08-31',
                    20,
                    160
                )
                """,
                {
                    "cooperative_id": cooperative_id,
                    "worker_id": foreign_worker_id,
                },
            )
    finally:
        engine.dispose()
        with admin_engine.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True, if_exists=True))
        admin_engine.dispose()
        if original_database_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = original_database_url
        get_settings.cache_clear()


def test_exact_money_and_row_level_security():
    schema = f"agro_money_{uuid4().hex}"
    original_database_url = os.environ.get("DATABASE_URL")
    admin_engine = create_engine(DATABASE_URL)
    engine = _engine_for_schema(DATABASE_URL, schema)
    config = _config(engine.url.render_as_string(hide_password=False))
    try:
        _reset_schema(admin_engine, schema)
        _create_metadata(engine, schema)
        with engine.begin() as connection:
            connection.execute(
                text("ALTER TABLE workers ALTER COLUMN wage_rate TYPE double precision")
            )
            connection.execute(
                text("INSERT INTO cooperatives (id, name, subscription_plan) VALUES (1, 'C', 'starter')")
            )
            connection.execute(
                text(
                    "INSERT INTO workers (cooperative_id, name, phone, wage_rate, pay_type) "
                    "VALUES (1, 'W', '0240000001', 0.1::float8 + 0.2::float8, 'hourly')"
                )
            )
            connection.execute(
                text("INSERT INTO farmers (name, phone, email) VALUES ('F', '0240000009', '')")
            )
        _run_stamp(config, engine, schema, "025_payroll_pay_rules")
        _run_upgrade(config, engine, schema)

        with engine.connect() as connection:
            assert (
                connection.execute(text("SELECT wage_rate::text FROM workers")).scalar_one()
                == "0.30"
            )
            assert connection.execute(text("SELECT email FROM farmers")).scalar_one() is None
            # A later migration that adds a table must switch RLS on for it too.
            unprotected = connection.execute(
                text(
                    "SELECT relname FROM pg_class WHERE relkind IN ('r', 'p') "
                    "AND relnamespace = current_schema()::regnamespace "
                    "AND NOT relrowsecurity"
                )
            ).scalars()
            assert list(unprotected) == []
        # The application's own role keeps reading and writing.
        with engine.begin() as connection:
            updated = connection.execute(text("UPDATE workers SET name = 'X'"))
            assert updated.rowcount == 1

        with engine.connect() as connection:
            config.attributes["connection"] = connection
            command.downgrade(config, "025_payroll_pay_rules")
            config.attributes.pop("connection", None)
            connection.commit()
        types = {c["name"]: c["type"] for c in inspect(engine).get_columns("workers")}
        assert str(types["wage_rate"]) == "DOUBLE PRECISION"
    finally:
        engine.dispose()
        with admin_engine.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True, if_exists=True))
        admin_engine.dispose()
        if original_database_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = original_database_url
        get_settings.cache_clear()
