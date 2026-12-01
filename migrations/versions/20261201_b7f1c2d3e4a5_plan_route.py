"""plan routes: destination, ride and walk time

Revision ID: b7f1c2d3e4a5
Revises: 9f1c2d7a4b30
Create Date: 2026-12-01

A plan could only name one stop plus a manual lead time. A route plan needs the
destination and the split between walking and riding; the estimate itself is
computed, so only the inputs are stored.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "b7f1c2d3e4a5"
down_revision: str | None = "9f1c2d7a4b30"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("plans", sa.Column("dest_stop_id", sa.String(64), nullable=False,
                                     server_default=""))
    op.add_column("plans", sa.Column("dest_name", sa.String(120), nullable=False,
                                     server_default=""))
    op.add_column("plans", sa.Column("ride_min", sa.Integer(), nullable=False,
                                     server_default="0"))
    op.add_column("plans", sa.Column("walk_min", sa.Integer(), nullable=False,
                                     server_default="0"))


def downgrade() -> None:
    op.drop_column("plans", "walk_min")
    op.drop_column("plans", "ride_min")
    op.drop_column("plans", "dest_name")
    op.drop_column("plans", "dest_stop_id")