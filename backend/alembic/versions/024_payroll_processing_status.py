"""Add the ``processing`` wage payout status.

Payouts are marked ``processing`` before the transfer is sent so they cannot be
sent twice. Databases built by migrations store the status as text and need no
change; those built from the models use a PostgreSQL enum.

Revision ID: 024_payroll_processing
Revises: 023_mixed_commerce
"""

from collections.abc import Sequence

from alembic import op

revision: str = "024_payroll_processing"
down_revision: str | Sequence[str] | None = "023_mixed_commerce"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(
        """
        DO $$
        BEGIN
            IF to_regtype('payoutstatus') IS NOT NULL THEN
                ALTER TYPE payoutstatus ADD VALUE IF NOT EXISTS 'processing';
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    # PostgreSQL cannot drop an enum value, and an unused one is harmless.
    pass
