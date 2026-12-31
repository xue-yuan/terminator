"""push notifications

Two new tables, nothing else touched: safe to run before the backend that uses
them is deployed (the one running now never looks at them).

Revision ID: c9d4e2a7f1b8
Revises: b5e1d7c3a9f2
Create Date: 2026-12-31 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c9d4e2a7f1b8"
down_revision: str | None = "b5e1d7c3a9f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "push_subscriptions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("endpoint", sa.Text(), nullable=False, unique=True),
        sa.Column("p256dh", sa.String(200), nullable=False),
        sa.Column("auth", sa.String(100), nullable=False),
        sa.Column("friend_workouts", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("high_fives", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("team_goal", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("rest_over", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("rest_token", sa.Uuid()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_push_subscriptions_user_id", "push_subscriptions", ["user_id"])
    op.create_table(
        "push_events",
        sa.Column("kind", sa.String(20), primary_key=True),
        sa.Column("key", sa.String(100), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("push_events")
    op.drop_index("ix_push_subscriptions_user_id", table_name="push_subscriptions")
    op.drop_table("push_subscriptions")
