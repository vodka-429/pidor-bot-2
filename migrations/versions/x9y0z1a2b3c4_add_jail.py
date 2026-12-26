"""add jail, officer and status tags

Revision ID: x9y0z1a2b3c4
Revises: w8x9y0z1a2b3
Create Date: 2026-12-27 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
import sqlmodel


revision = 'x9y0z1a2b3c4'
down_revision = 'w8x9y0z1a2b3'
branch_labels = None
depends_on = None


# Повешенные плашки "должник" переезжают из coincredit в gameplayer.
# Старые колонки coincredit не удаляются: они нужны для отката.
TRANSFER_DEBTOR_TAGS_SQL = """
UPDATE gameplayer SET
    status_tag = 'должник',
    status_tag_visible = (
        SELECT c.tag_visible FROM coincredit c
        WHERE c.game_id = gameplayer.game_id AND c.user_id = gameplayer.user_id AND c.tag_applied
        ORDER BY c.id DESC LIMIT 1
    ),
    status_tag_previous = (
        SELECT c.previous_tag FROM coincredit c
        WHERE c.game_id = gameplayer.game_id AND c.user_id = gameplayer.user_id AND c.tag_applied
        ORDER BY c.id DESC LIMIT 1
    )
WHERE EXISTS (
    SELECT 1 FROM coincredit c
    WHERE c.game_id = gameplayer.game_id AND c.user_id = gameplayer.user_id AND c.tag_applied
)
"""


def upgrade() -> None:
    op.create_table(
        'jailsentence',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('game_id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('officer_id', sa.Integer(), nullable=False),
        sa.Column('reason', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('duel_id', sa.Integer(), nullable=True),
        sa.Column('credit_id', sa.Integer(), nullable=True),
        sa.Column('jailed_on', sa.Date(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('expires_at', sa.DateTime(), nullable=False),
        sa.Column('released_at', sa.DateTime(), nullable=True),
        sa.Column('release_reason', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column('skipped_year', sa.Integer(), nullable=True),
        sa.Column('skipped_day', sa.Integer(), nullable=True),
        sa.Column('bail_payer_id', sa.Integer(), nullable=True),
        sa.Column('bail_amount', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['game_id'], ['game.id']),
        sa.ForeignKeyConstraint(['user_id'], ['tguser.id']),
        sa.ForeignKeyConstraint(['officer_id'], ['tguser.id']),
        sa.ForeignKeyConstraint(['bail_payer_id'], ['tguser.id']),
        sa.ForeignKeyConstraint(['duel_id'], ['coinduel.id']),
        sa.ForeignKeyConstraint(['credit_id'], ['coincredit.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('game_id', 'jailed_on', name='unique_jail_sentence_day'),
        sa.UniqueConstraint('duel_id', name='unique_jail_sentence_duel'),
    )
    op.create_index(
        'unique_active_jail_sentence', 'jailsentence', ['game_id', 'user_id'], unique=True,
        postgresql_where=sa.text('released_at IS NULL'),
        sqlite_where=sa.text('released_at IS NULL'),
    )
    op.create_table(
        'officerterm',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('game_id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('week_start', sa.Date(), nullable=False),
        sa.Column('score', sa.Integer(), nullable=False),
        sa.Column('started_at', sa.DateTime(), nullable=False),
        sa.Column('ended_at', sa.DateTime(), nullable=True),
        sa.Column('end_reason', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.ForeignKeyConstraint(['game_id'], ['game.id']),
        sa.ForeignKeyConstraint(['user_id'], ['tguser.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'unique_open_officer_term', 'officerterm', ['game_id'], unique=True,
        postgresql_where=sa.text('ended_at IS NULL'),
        sqlite_where=sa.text('ended_at IS NULL'),
    )
    op.add_column('gameplayer', sa.Column('status_tag', sqlmodel.sql.sqltypes.AutoString(), nullable=True))
    # server_default обязателен: при выкатке старый под ещё пишет без этой колонки
    op.add_column('gameplayer', sa.Column(
        'status_tag_visible', sa.Boolean(), nullable=False, server_default=sa.false(),
    ))
    op.add_column(
        'gameplayer', sa.Column('status_tag_previous', sqlmodel.sql.sqltypes.AutoString(), nullable=True),
    )
    op.execute(TRANSFER_DEBTOR_TAGS_SQL)


def downgrade() -> None:
    op.drop_column('gameplayer', 'status_tag_previous')
    op.drop_column('gameplayer', 'status_tag_visible')
    op.drop_column('gameplayer', 'status_tag')
    op.drop_index('unique_open_officer_term', table_name='officerterm')
    op.drop_table('officerterm')
    op.drop_index('unique_active_jail_sentence', table_name='jailsentence')
    op.drop_table('jailsentence')
