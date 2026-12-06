"""consentimiento de ciclo menstrual por atleta

Revision ID: c2d3e4f5a6b7
Revises: b1a2c3d4e5f6
Create Date: 2026-12-06 16:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c2d3e4f5a6b7"
down_revision: Union[str, Sequence[str], None] = "b1a2c3d4e5f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("athlete") as batch:
        batch.add_column(
            sa.Column("menstrual_tracking_consent", sa.String(length=16), nullable=True)
        )
        batch.add_column(
            sa.Column("menstrual_consent_updated_at", sa.DateTime(timezone=True), nullable=True)
        )


def downgrade() -> None:
    with op.batch_alter_table("athlete") as batch:
        batch.drop_column("menstrual_consent_updated_at")
        batch.drop_column("menstrual_tracking_consent")
