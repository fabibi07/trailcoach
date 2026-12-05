"""race goal kind (trail/running)

Revision ID: 9d4e5f6a7b32
Revises: 8c3d4e5f6a21
Create Date: 2026-12-05 00:45:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "9d4e5f6a7b32"
down_revision: Union[str, Sequence[str], None] = "8c3d4e5f6a21"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "race_goal",
        sa.Column("kind", sa.String(length=16), nullable=False, server_default="trail"),
    )


def downgrade() -> None:
    op.drop_column("race_goal", "kind")
