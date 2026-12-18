"""Human-friendly ticket numbers (shown as ONB-<n>) for workflows.

Additive: a new sequence and column. Existing workflows are numbered in creation order.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Ticket numbers start at 1001 (shown as ONB-1001).


def upgrade() -> None:
    op.execute("CREATE SEQUENCE workflow_ticket_seq START WITH 1001")
    op.add_column("workflows", sa.Column("ticket_number", sa.BigInteger(), nullable=True))
    op.execute(
        """
        UPDATE workflows w SET ticket_number = numbered.n
        FROM (
            SELECT id, 1000 + ROW_NUMBER() OVER (ORDER BY created_at, id) AS n
            FROM workflows
        ) AS numbered
        WHERE w.id = numbered.id
        """
    )
    # Continue the sequence after the backfilled numbers (or at 1001 if there were none).
    op.execute(
        "SELECT setval('workflow_ticket_seq', "
        "COALESCE((SELECT MAX(ticket_number) FROM workflows), 1000) + 1, false)"
    )
    op.alter_column(
        "workflows",
        "ticket_number",
        nullable=False,
        server_default=sa.text("nextval('workflow_ticket_seq')"),
    )
    op.create_unique_constraint("uq_workflows_ticket_number", "workflows", ["ticket_number"])
    op.execute("ALTER SEQUENCE workflow_ticket_seq OWNED BY workflows.ticket_number")


def downgrade() -> None:
    op.drop_constraint("uq_workflows_ticket_number", "workflows", type_="unique")
    op.drop_column("workflows", "ticket_number")  # also drops the owned sequence
