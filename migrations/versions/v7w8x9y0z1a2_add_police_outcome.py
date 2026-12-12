"""add police call outcome

Revision ID: v7w8x9y0z1a2
Revises: u6v7w8x9y0z1
Create Date: 2026-12-12 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
import sqlmodel


revision = 'v7w8x9y0z1a2'
down_revision = 'u6v7w8x9y0z1'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        'policecall',
        sa.Column('outcome', sqlmodel.sql.sqltypes.AutoString(), nullable=False, server_default='normal'),
    )


def downgrade() -> None:
    op.drop_column('policecall', 'outcome')
