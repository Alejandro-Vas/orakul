from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "events" in inspector.get_table_names():
        existing = {i["name"] for i in inspector.get_indexes("events")}
        if "idx_events_user" not in existing:
            op.create_index("idx_events_user", "events", ["user_id"])
        if "idx_events_ts" not in existing:
            op.create_index("idx_events_ts", "events", ["ts"])
        return
    op.create_table(
        "events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("ts", sa.REAL(), nullable=False),
        sa.Column("direction", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("username", sa.Text(), nullable=True),
        sa.Column("full_name", sa.Text(), nullable=True),
        sa.Column("chat_id", sa.Integer(), nullable=False),
        sa.Column("chat_type", sa.Text(), nullable=True),
        sa.Column("text", sa.Text(), nullable=True),
    )
    op.create_index("idx_events_user", "events", ["user_id"])
    op.create_index("idx_events_ts", "events", ["ts"])


def downgrade() -> None:
    op.drop_index("idx_events_ts", table_name="events")
    op.drop_index("idx_events_user", table_name="events")
    op.drop_table("events")