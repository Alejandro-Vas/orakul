from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0007"
down_revision: Union[str, None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "system_metrics" in inspector.get_table_names():
        return
    op.create_table(
        "system_metrics",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("ts", sa.Float(), nullable=False),
        sa.Column("used_mb", sa.Integer(), nullable=False),
        sa.Column("total_mb", sa.Integer(), nullable=False),
    )
    op.create_index("ix_system_metrics_ts", "system_metrics", ["ts"])


def downgrade() -> None:
    op.drop_index("ix_system_metrics_ts", table_name="system_metrics")
    op.drop_table("system_metrics")