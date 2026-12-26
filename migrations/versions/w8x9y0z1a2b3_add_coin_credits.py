"""add coin credits

Revision ID: w8x9y0z1a2b3
Revises: v7w8x9y0z1a2
Create Date: 2026-12-26 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
import sqlmodel


revision = 'w8x9y0z1a2b3'
down_revision = 'v7w8x9y0z1a2'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'coincredit',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('game_id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('rate_bp', sa.Integer(), nullable=False),
        sa.Column('term_days', sa.Integer(), nullable=False),
        sa.Column('principal', sa.Integer(), nullable=False),
        sa.Column('interest', sa.Integer(), nullable=False),
        sa.Column('penalty', sa.Integer(), nullable=False),
        sa.Column('principal_paid', sa.Integer(), nullable=False),
        sa.Column('interest_paid', sa.Integer(), nullable=False),
        sa.Column('penalty_paid', sa.Integer(), nullable=False),
        sa.Column('opened_date', sa.Date(), nullable=False),
        sa.Column('due_on', sa.Date(), nullable=False),
        sa.Column('extended_on', sa.Date(), nullable=True),
        sa.Column('reminded_for', sa.Date(), nullable=True),
        sa.Column('overdue_since', sa.Date(), nullable=True),
        sa.Column('frozen_on', sa.Date(), nullable=True),
        sa.Column('grace_used', sa.Boolean(), nullable=False),
        sa.Column('tag_applied', sa.Boolean(), nullable=False),
        sa.Column('tag_visible', sa.Boolean(), nullable=False),
        sa.Column('previous_tag', sqlmodel.AutoString(), nullable=True),
        sa.Column('status', sqlmodel.AutoString(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('closed_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['game_id'], ['game.id']),
        sa.ForeignKeyConstraint(['user_id'], ['tguser.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'ix_coincredit_game_status', 'coincredit', ['game_id', 'status', 'due_on'], unique=False,
    )
    op.create_index(
        'unique_open_coin_credit', 'coincredit', ['game_id', 'user_id'], unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )


def downgrade() -> None:
    op.drop_index('unique_open_coin_credit', table_name='coincredit')
    op.drop_index('ix_coincredit_game_status', table_name='coincredit')
    op.drop_table('coincredit')
