from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0005"
down_revision: Union[str, None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "game_scores" in inspector.get_table_names():
        return
    op.create_table(
        "game_scores",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("game", sa.Text(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("points", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index(
        "idx_game_scores_game_key", "game_scores", ["game", "key"], unique=True
    )


def downgrade() -> None:
    op.drop_index("idx_game_scores_game_key", table_name="game_scores")
    op.drop_table("game_scores")