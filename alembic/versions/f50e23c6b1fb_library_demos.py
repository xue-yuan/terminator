"""library: demo animations

Revision ID: f50e23c6b1fb
Revises: a3d9c7e5b1f2
Create Date: 2026-12-19 18:00:00

Library entries can show a demo animation of how the exercise is done: the id
of one the frontend bundles (public/demos/<id>.webp, © Gym visual). The
library's entries get the one that matches them, by name, so an entry an admin
renamed or never added is skipped. updated_at moves, so devices download the
library again. Any backend can run with the column there, so run it before the
deploy (a backend that knows demos lists them).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f50e23c6b1fb"
down_revision: str | None = "a3d9c7e5b1f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (library name, demo id)
DEMOS = [
    ("Ab Wheel Rollout", "0857"),
    ("Arnold Press", "2137"),
    ("Back Extension", "0489"),
    ("Barbell Row", "0027"),
    ("Bench Press", "0025"),
    ("Bicep Curl", "0031"),
    ("Bulgarian Split Squat", "0410"),
    ("Cable Crunch", "0175"),
    ("Cable Curl", "0868"),
    ("Cable Fly", "0227"),
    ("Cable Lateral Raise", "0192"),
    ("Cable Overhead Tricep Extension", "0194"),
    ("Cable Twist", "0243"),
    ("Calf Raise", "0605"),
    ("Captain’s Chair Knee Raise", "2963"),
    ("Chest Press Machine", "0577"),
    ("Chest-Supported Rear Delt Fly (45°)", "0326"),
    ("Chest-Supported Rear Delt Fly (60°)", "0326"),
    ("Chest-Supported Rear Delt Fly (75°)", "0326"),
    ("Chin-up", "1326"),
    ("Close-Grip Bench Press", "0030"),
    ("Crunch", "0274"),
    ("Deadlift", "0032"),
    ("Decline Bench Press", "0033"),
    ("Decline Chest Press Machine", "1300"),
    ("Dips", "0251"),
    ("Dumbbell Bench Press", "0289"),
    ("Dumbbell Curl", "0294"),
    ("Dumbbell Fly", "0308"),
    ("Dumbbell Row", "0292"),
    ("Dumbbell Shoulder Press", "0405"),
    ("Elliptical", "2141"),
    ("Face Pull", "0233"),
    ("Front Raise", "0310"),
    ("Front Squat", "0042"),
    ("Goblet Squat", "1760"),
    ("Hack Squat", "0743"),
    ("Hammer Curl", "0313"),
    ("Hanging Leg Raise", "0472"),
    ("Hip Abduction", "0597"),
    ("Hip Adduction", "0598"),
    ("Hip Thrust", "1409"),
    ("Incline Bench Press", "0047"),
    ("Incline Chest Press Machine", "1299"),
    ("Incline Dumbbell Press", "0314"),
    ("Incline Walk", "3666"),
    ("Iso-Lateral Low Row", "0571"),
    ("Iso-Lateral Pulldown", "0579"),
    ("Jump Rope", "2612"),
    ("L-Sit", "3419"),
    ("Lat Pulldown", "0198"),
    ("Lateral Raise", "0334"),
    ("Leg Curl", "0599"),
    ("Leg Extension", "0585"),
    ("Leg Press", "0739"),
    ("Long Head Bicep Curl", "0318"),
    ("Lunge", "0336"),
    ("Machine Row", "1350"),
    ("Machine Shoulder Press", "0587"),
    ("Overhead Press", "1457"),
    ("Overhead Tricep Extension", "0430"),
    ("Parallel Bar Dips", "1767"),
    ("Pec Deck", "0596"),
    ("Plank", "2135"),
    ("Preacher Curl", "0070"),
    ("Pull-up", "0652"),
    ("Push-up", "0662"),
    ("Rear Delt Fly", "0602"),
    ("Romanian Deadlift", "0085"),
    ("Russian Twist", "0687"),
    ("Seated Cable Row", "0861"),
    ("Seated Calf Raise", "0594"),
    ("Shrug", "0406"),
    ("Side Plank", "0705"),
    ("Skull Crusher", "0060"),
    ("Squat", "0043"),
    ("Stair Climber", "2311"),
    ("Standing Decline Chest Fly", "0155"),
    ("Stationary Bike", "2138"),
    ("Straight-Arm Pulldown", "0238"),
    ("Sumo Deadlift", "0117"),
    ("T-Bar Row", "0606"),
    ("Treadmill", "3666"),
    ("Tricep Pushdown", "0201"),
    ("Upright Row", "0120"),
    ("Wide-Grip Seated Cable Row", "0218"),
]


def upgrade() -> None:
    op.add_column("catalog_exercises", sa.Column("demo", sa.String(length=10), nullable=True))
    conn = op.get_bind()
    update = sa.text("UPDATE catalog_exercises SET demo = :demo, updated_at = now() WHERE lower(name) = :name")
    for name, demo in DEMOS:
        conn.execute(update, {"name": name.lower(), "demo": demo})


def downgrade() -> None:
    op.drop_column("catalog_exercises", "demo")
    op.execute("UPDATE catalog_exercises SET updated_at = now()")
