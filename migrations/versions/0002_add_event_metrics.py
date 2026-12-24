from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    existing = {c["name"] for c in inspector.get_columns("events")}
    new_columns = (
        ("duration_ms", sa.REAL()),
        ("status", sa.Text()),
        ("msg_id", sa.Integer()),
        ("total_ms", sa.REAL()),
    )
    for name, col_type in new_columns:
        if name not in existing:
            op.add_column("events", sa.Column(name, col_type, nullable=True))
    existing_indexes = {i["name"] for i in inspector.get_indexes("events")}
    if "idx_events_msg" not in existing_indexes:
        op.create_index("idx_events_msg", "events", ["msg_id"])


def downgrade() -> None:
    op.drop_index("idx_events_msg", table_name="events")
    op.drop_column("events", "total_ms")
    op.drop_column("events", "msg_id")
    op.drop_column("events", "status")
    op.drop_column("events", "duration_ms")