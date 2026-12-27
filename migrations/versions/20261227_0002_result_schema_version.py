"""Record the contract version of each stored result, and widen the engine version.

Revision ID: 20261227_0002
Revises: 20260801_0001
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261227_0002"
down_revision: str | None = "20260801_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The downgrade runs this first. It raises while a row holds what the earlier revision cannot
# keep, and the lock keeps such a row out between the check and the change.
REFUSE_WHAT_0001_CANNOT_KEEP = """
DO $$
BEGIN
    LOCK TABLE simulation_runs IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM simulation_runs WHERE length(engine_version) > 16) THEN
        RAISE EXCEPTION 'simulation_runs holds an engine version of more than 16 characters, which revision 20260801_0001 cannot keep. Nothing was changed.';
    END IF;
    IF EXISTS (SELECT 1 FROM simulation_runs WHERE result_schema_version <> '1.0.0') THEN
        RAISE EXCEPTION 'simulation_runs holds a result that is not version 1.0.0, and revision 20260801_0001 does not record the version of a result. Nothing was changed.';
    END IF;
END
$$
"""


def upgrade() -> None:
    # The rows that exist hold version 1.0.0 results: no other version was stored before.
    op.add_column(
        "simulation_runs",
        sa.Column(
            "result_schema_version", sa.String(length=16), server_default="1.0.0", nullable=False
        ),
    )
    op.alter_column("simulation_runs", "result_schema_version", server_default=None)
    op.alter_column(
        "simulation_runs",
        "engine_version",
        existing_type=sa.String(length=16),
        type_=sa.String(length=64),
        existing_nullable=False,
    )


def downgrade() -> None:
    op.execute(REFUSE_WHAT_0001_CANNOT_KEEP)
    op.alter_column(
        "simulation_runs",
        "engine_version",
        existing_type=sa.String(length=64),
        type_=sa.String(length=16),
        existing_nullable=False,
    )
    op.drop_column("simulation_runs", "result_schema_version")
