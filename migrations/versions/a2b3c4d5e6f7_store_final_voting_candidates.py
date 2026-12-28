"""Store the original candidates for each final ballot.

Revision ID: a2b3c4d5e6f7
Revises: z1a2b3c4d5e6
"""
from alembic import op
import sqlalchemy as sa


revision = "a2b3c4d5e6f7"
down_revision = "z1a2b3c4d5e6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("finalvoting", sa.Column("candidate_ids_data", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("finalvoting", "candidate_ids_data")
