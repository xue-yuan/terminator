"""goals and body measurements

Two new tables, nothing else touched: safe to run before the backend that uses
them is deployed (the one running now never looks at them).

Revision ID: b5e1d7c3a9f2
Revises: f50e23c6b1fb
Create Date: 2026-12-25 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b5e1d7c3a9f2"
down_revision: str | None = "f50e23c6b1fb"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "body_measurements",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("measured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("unit", sa.String(2), nullable=False),
        sa.Column("waist", sa.Float()),
        sa.Column("chest", sa.Float()),
        sa.Column("arm", sa.Float()),
        sa.Column("thigh", sa.Float()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("unit IN ('cm', 'in')", name="body_measurements_unit_check"),
    )
    op.create_index("ix_body_measurements_user_measured", "body_measurements", ["user_id", "measured_at"])

    op.create_table(
        "goals",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("exercise_id", sa.Uuid(), sa.ForeignKey("exercises.id", ondelete="CASCADE")),
        sa.Column("target", sa.Float(), nullable=False),
        sa.Column("reps", sa.Integer()),
        sa.Column("unit", sa.String(2), nullable=False),
        sa.Column("start", sa.Float()),
        sa.Column("deadline", sa.Date()),
        sa.Column("achieved_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("kind IN ('lift', 'body_weight')", name="goals_kind_check"),
        sa.CheckConstraint("unit IN ('kg', 'lb')", name="goals_unit_check"),
        sa.CheckConstraint("(kind = 'lift') = (exercise_id IS NOT NULL)", name="goals_exercise_check"),
    )
    op.create_index("ix_goals_user", "goals", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_goals_user", table_name="goals")
    op.drop_table("goals")
    op.drop_index("ix_body_measurements_user_measured", table_name="body_measurements")
    op.drop_table("body_measurements")
