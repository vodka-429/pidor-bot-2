"""add roulette casino

Revision ID: u6v7w8x9y0z1
Revises: t5u6v7w8x9y0
Create Date: 2026-12-09 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
import sqlmodel


revision = 'u6v7w8x9y0z1'
down_revision = 't5u6v7w8x9y0'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'roulettetable',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('game_id', sa.Integer(), nullable=False),
        sa.Column('opener_id', sa.Integer(), nullable=False),
        sa.Column('opened_year', sa.Integer(), nullable=False),
        sa.Column('opened_day', sa.Integer(), nullable=False),
        sa.Column('status', sqlmodel.AutoString(), nullable=False),
        sa.Column('message_id', sa.Integer(), nullable=True),
        sa.Column('reserve', sa.Integer(), nullable=False),
        sa.Column('result_number', sa.Integer(), nullable=True),
        sa.Column('total_staked', sa.Integer(), nullable=False),
        sa.Column('total_paid', sa.Integer(), nullable=False),
        sa.Column('spin_year', sa.Integer(), nullable=True),
        sa.Column('spin_day', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('spun_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['game_id'], ['game.id']),
        sa.ForeignKeyConstraint(['opener_id'], ['tguser.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'ix_roulettetable_game_day', 'roulettetable', ['game_id', 'opened_year', 'opened_day'], unique=False,
    )
    op.create_index(
        'unique_open_roulette_table', 'roulettetable', ['game_id'], unique=True,
        postgresql_where=sa.text("status = 'open'"),
    )

    op.create_table(
        'roulettebet',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('table_id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('field', sqlmodel.AutoString(), nullable=False),
        sa.Column('amount', sa.Integer(), nullable=False),
        sa.Column('year', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['table_id'], ['roulettetable.id']),
        sa.ForeignKeyConstraint(['user_id'], ['tguser.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_roulettebet_table_user', 'roulettebet', ['table_id', 'user_id'], unique=False)

    op.add_column('gameplayer', sa.Column('roulette_chip', sa.Integer(), nullable=True))
    op.add_column('gameresult', sa.Column('created_at', sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column('gameresult', 'created_at')
    op.drop_column('gameplayer', 'roulette_chip')
    op.drop_index('ix_roulettebet_table_user', table_name='roulettebet')
    op.drop_table('roulettebet')
    op.drop_index('unique_open_roulette_table', table_name='roulettetable')
    op.drop_index('ix_roulettetable_game_day', table_name='roulettetable')
    op.drop_table('roulettetable')
