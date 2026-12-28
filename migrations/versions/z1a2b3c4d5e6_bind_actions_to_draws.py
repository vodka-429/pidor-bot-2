"""Bind officer arrests and short-lived Telegram actions to a main draw.

Revision ID: z1a2b3c4d5e6
Revises: y0z1a2b3c4d5
"""
from alembic import op
import sqlalchemy as sa


revision = "z1a2b3c4d5e6"
down_revision = "y0z1a2b3c4d5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("gameresult", sa.Column("result_sent_at", sa.DateTime(), nullable=True))
    # Inline REFERENCES works on PostgreSQL and SQLite without rebuilding partial indexes.
    op.execute("ALTER TABLE jailsentence ADD COLUMN officer_draw_id INTEGER REFERENCES gameresult(id)")
    # A draw ID is unique across chats. Admin and pre-upgrade rows keep NULL and their original dates.
    op.create_index("unique_jail_sentence_draw", "jailsentence", ["officer_draw_id"], unique=True)
    op.drop_index("unique_jail_sentence_day", table_name="jailsentence")


def downgrade() -> None:
    duplicates = op.get_bind().execute(sa.text(
        "SELECT 1 FROM jailsentence WHERE reason != 'admin' "
        "GROUP BY game_id, jailed_on HAVING COUNT(*) > 1 LIMIT 1"
    )).first()
    if duplicates:
        raise RuntimeError(
            "Cannot downgrade without losing history. Several officer arrests share a chat and calendar day."
        )
    op.create_index(
        "unique_jail_sentence_day", "jailsentence", ["game_id", "jailed_on"], unique=True,
        postgresql_where=sa.text("reason != 'admin'"), sqlite_where=sa.text("reason != 'admin'"),
    )
    op.drop_index("unique_jail_sentence_draw", table_name="jailsentence")
    op.drop_column("jailsentence", "officer_draw_id")
    op.drop_column("gameresult", "result_sent_at")
