from datetime import datetime

from uuid import UUID

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, Uuid, func, true
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.workout import utcnow


class PushSubscription(Base):
    """A device that gets notifications (Web Push): where its push service
    takes them (`endpoint`) and the keys they're encrypted with. One per device;
    each device chooses what it's told about."""

    __tablename__ = "push_subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    endpoint: Mapped[str] = mapped_column(Text, unique=True)
    p256dh: Mapped[str] = mapped_column(String(200))
    auth: Mapped[str] = mapped_column(String(100))
    # What this device is told about.
    friend_workouts: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    high_fives: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    team_goal: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    rest_over: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    # The rest under way on this device: the callback for it carries this token;
    # one for a rest since changed or skipped doesn't match, and is ignored.
    rest_token: Mapped[UUID | None] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


class PushEvent(Base):
    """Something told about once: a finished workout, a high-five, a week's goal
    reached. Taking a high-five back and giving it again, or deleting a workout
    and syncing it again, doesn't tell anyone twice."""

    __tablename__ = "push_events"

    kind: Mapped[str] = mapped_column(String(20), primary_key=True)
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
