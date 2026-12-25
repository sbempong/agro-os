"""Store money as exact decimals and close Supabase's direct data API.

Money columns were ``double precision``, which cannot hold most pesewa amounts
exactly. They become ``numeric(18, 2)``, like the settlement tables. Existing
values are rounded to the pesewa.

Row-level security is switched on for every table, with no policies added.
Supabase serves the ``public`` schema over its own REST API, and a table
without RLS is readable there by anyone holding the project's public key.
AgroOS only talks to the database through FastAPI, whose role owns the tables
and is therefore exempt, so nothing changes for the application.

A farmer without an email was sometimes saved with an empty one. Emails are
unique, so the second such farmer could not be saved. Empty becomes NULL.

Revision ID: 026_exact_money_and_rls
Revises: 025_payroll_pay_rules
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect

from alembic import op

revision: str = "026_exact_money_and_rls"
down_revision: str | Sequence[str] | None = "025_payroll_pay_rules"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_MONEY = (
    ("transactions", "amount"),
    ("loans", "amount"),
    ("pending_checkouts", "amount"),
    ("workers", "wage_rate"),
    ("wage_payouts", "wage_rate"),
    ("wage_payouts", "gross_amount"),
)


def _alter_money(new_type: sa.types.TypeEngine, using: str) -> None:
    inspector = sa_inspect(op.get_bind())
    for table, column in _MONEY:
        current = {c["name"]: c["type"] for c in inspector.get_columns(table)}[column]
        # Float is a subclass of Numeric in SQLAlchemy, so compare both ways.
        if isinstance(current, sa.Float) == isinstance(new_type, sa.Float):
            continue
        op.alter_column(
            table, column, type_=new_type, postgresql_using=using.format(column=column)
        )


def upgrade() -> None:
    op.execute("UPDATE farmers SET email = NULL WHERE trim(email) = ''")
    if op.get_bind().dialect.name != "postgresql":
        return
    _alter_money(sa.Numeric(18, 2), "round({column}::numeric, 2)")
    # Only tables this role owns: it may not alter others, and owning them is
    # what exempts the application from RLS.
    op.execute(
        """
        DO $$
        DECLARE item record;
        BEGIN
            FOR item IN
                SELECT c.oid::regclass AS name
                FROM pg_class c
                WHERE c.relnamespace = current_schema()::regnamespace
                  AND c.relkind IN ('r', 'p')
                  AND NOT c.relrowsecurity
                  AND pg_has_role(c.relowner, 'USAGE')
            LOOP
                EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', item.name);
            END LOOP;
        END $$
        """
    )


def downgrade() -> None:
    # RLS stays on: which tables had it before is not recorded, and turning it
    # off would expose them again. The previous release works with it.
    if op.get_bind().dialect.name == "postgresql":
        _alter_money(sa.Float(), "{column}::double precision")
