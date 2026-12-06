"""base multiusuario: user, coach_athlete_access, sync_job, athlete.user_id

Revision ID: b1a2c3d4e5f6
Revises: 9d4e5f6a7b32
Create Date: 2026-12-06 12:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b1a2c3d4e5f6"
down_revision: Union[str, Sequence[str], None] = "9d4e5f6a7b32"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "user",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("display_name", sa.String(length=120), nullable=True),
        sa.Column("picture_url", sa.String(length=500), nullable=True),
        sa.Column("google_sub", sa.String(length=64), nullable=True),
        sa.Column("role", sa.String(length=16), nullable=False, server_default="athlete"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="invited"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("email"),
        sa.UniqueConstraint("google_sub"),
    )
    op.create_index("ix_user_email", "user", ["email"])

    op.create_table(
        "coach_athlete_access",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("coach_user_id", sa.Uuid(), nullable=False),
        sa.Column("athlete_id", sa.Uuid(), nullable=False),
        sa.Column(
            "access_level", sa.String(length=16), nullable=False, server_default="read"
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["coach_user_id"], ["user.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["athlete_id"], ["athlete.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("coach_user_id", "athlete_id"),
    )
    op.create_index(
        "ix_coach_athlete_access_coach_user_id", "coach_athlete_access", ["coach_user_id"]
    )
    op.create_index(
        "ix_coach_athlete_access_athlete_id", "coach_athlete_access", ["athlete_id"]
    )

    op.create_table(
        "sync_job",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("athlete_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False, server_default="daily"),
        sa.Column(
            "status", sa.String(length=16), nullable=False, server_default="pending"
        ),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_safe_message", sa.Text(), nullable=True),
        sa.Column("stats_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["athlete_id"], ["athlete.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_sync_job_athlete_id", "sync_job", ["athlete_id"])
    op.create_index("ix_sync_job_status", "sync_job", ["status"])

    with op.batch_alter_table("athlete") as batch:
        batch.add_column(sa.Column("user_id", sa.Uuid(), nullable=True))
        batch.add_column(
            sa.Column(
                "status", sa.String(length=16), nullable=False, server_default="active"
            )
        )
        batch.add_column(
            sa.Column(
                "onboarding_status",
                sa.String(length=16),
                nullable=False,
                server_default="complete",
            )
        )
        batch.create_foreign_key(
            "fk_athlete_user_id", "user", ["user_id"], ["id"], ondelete="SET NULL"
        )
        batch.create_index("ix_athlete_user_id", ["user_id"])


def downgrade() -> None:
    with op.batch_alter_table("athlete") as batch:
        batch.drop_index("ix_athlete_user_id")
        batch.drop_constraint("fk_athlete_user_id", type_="foreignkey")
        batch.drop_column("onboarding_status")
        batch.drop_column("status")
        batch.drop_column("user_id")

    op.drop_index("ix_sync_job_status", table_name="sync_job")
    op.drop_index("ix_sync_job_athlete_id", table_name="sync_job")
    op.drop_table("sync_job")

    op.drop_index("ix_coach_athlete_access_athlete_id", table_name="coach_athlete_access")
    op.drop_index(
        "ix_coach_athlete_access_coach_user_id", table_name="coach_athlete_access"
    )
    op.drop_table("coach_athlete_access")

    op.drop_index("ix_user_email", table_name="user")
    op.drop_table("user")
