"""admin arrest: daily jail limit only for the district officer

Revision ID: y0z1a2b3c4d5
Revises: x9y0z1a2b3c4
Create Date: 2026-12-27 18:00:00.000000

"""
from contextlib import contextmanager

from alembic import op
import sqlalchemy as sa


revision = 'y0z1a2b3c4d5'
down_revision = 'x9y0z1a2b3c4'
branch_labels = None
depends_on = None


@contextmanager
def _alter_jailsentence():
    """
    batch_alter_table: в Postgres - обычный ALTER TABLE. SQLite пересоздаёт таблицу и теряет
    WHERE у частичного индекса, поэтому там индекс снимается заранее и создаётся заново.
    """
    sqlite = op.get_bind().dialect.name == 'sqlite'
    if sqlite:
        op.drop_index('unique_active_jail_sentence', table_name='jailsentence')
    with op.batch_alter_table('jailsentence') as batch:
        yield batch
    if sqlite:
        op.create_index(
            'unique_active_jail_sentence', 'jailsentence', ['game_id', 'user_id'], unique=True,
            sqlite_where=sa.text('released_at IS NULL'),
        )


def upgrade() -> None:
    with _alter_jailsentence() as batch:
        batch.drop_constraint('unique_jail_sentence_day', type_='unique')
    op.create_index(
        'unique_jail_sentence_day', 'jailsentence', ['game_id', 'jailed_on'], unique=True,
        postgresql_where=sa.text("reason != 'admin'"),
        sqlite_where=sa.text("reason != 'admin'"),
    )


def downgrade() -> None:
    # Старое ограничение пускает одну посадку в день на чат. Историю сами не удаляем.
    duplicates = op.get_bind().execute(sa.text(
        "SELECT COUNT(*) FROM ("
        "SELECT 1 FROM jailsentence GROUP BY game_id, jailed_on HAVING COUNT(*) > 1"
        ") AS duplicated"
    )).scalar()
    if duplicates:
        raise RuntimeError(
            f"Cannot downgrade: {duplicates} chat-day(s) have several jail sentences (admin arrest). "
            "Restoring the unique constraint would require deleting rows; resolve them manually."
        )
    op.drop_index('unique_jail_sentence_day', table_name='jailsentence')
    with _alter_jailsentence() as batch:
        batch.create_unique_constraint('unique_jail_sentence_day', ['game_id', 'jailed_on'])
