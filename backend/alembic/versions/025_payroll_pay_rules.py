"""Keep current pay when wage rates start following the pay type.

Payroll used to pay ``hours x wage_rate`` to everyone, whatever their
``pay_type`` said. From this release the rate is per pay unit. ``daily`` was
only a default, so nobody can tell whether those rates were entered per hour or
per day. They become ``hourly``, which is how those workers are paid today, and
the farm owner picks another pay type when that is wrong. ``shift`` and
``monthly`` were chosen by hand and now mean what they say.

``wage_payouts.pay_type`` records which rule produced each amount. Payouts made
before this release all used hours.

Revision ID: 025_payroll_pay_rules
Revises: 024_payroll_processing
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect

from alembic import op

revision: str = "025_payroll_pay_rules"
down_revision: str | Sequence[str] | None = "024_payroll_processing"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _has_pay_type() -> bool:
    columns = sa_inspect(op.get_bind()).get_columns("wage_payouts")
    return "pay_type" in {column["name"] for column in columns}


def upgrade() -> None:
    if not _has_pay_type():
        op.add_column("wage_payouts", sa.Column("pay_type", sa.String(), nullable=True))
    op.execute("UPDATE wage_payouts SET pay_type = 'hourly' WHERE pay_type IS NULL")
    op.execute("UPDATE workers SET pay_type = 'hourly' WHERE pay_type = 'daily'")


def downgrade() -> None:
    # The previous release pays by the hour for every pay type but does not
    # accept the name "hourly".
    op.execute("UPDATE workers SET pay_type = 'daily' WHERE pay_type = 'hourly'")
    if _has_pay_type():
        op.drop_column("wage_payouts", "pay_type")
