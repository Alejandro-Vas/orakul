from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0003"
down_revision: Union[str, None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "user_facts" in inspector.get_table_names():
        return
    op.create_table(
        "user_facts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("fact", sa.Text(), nullable=False),
        sa.Column("created_at", sa.REAL(), nullable=False),
    )
    op.create_index("idx_user_facts_user", "user_facts", ["user_id"])


def downgrade() -> None:
    op.drop_index("idx_user_facts_user", table_name="user_facts")
    op.drop_table("user_facts")