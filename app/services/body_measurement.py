from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.body_measurement import BodyMeasurement
from app.models.workout import utcnow
from app.schemas.body_measurement import BodyMeasurementIn
from app.services.errors import NotFound


class BodyMeasurementService:
    """Tape measurements, like weigh-ins (app/services/body_weight.py): upserted by client id."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def list(self, user_id: int, limit: int | None = 2000) -> Sequence[BodyMeasurement]:
        """Newest first (all of them with `limit=None`)."""
        stmt = (
            select(BodyMeasurement)
            .where(BodyMeasurement.user_id == user_id)
            .order_by(BodyMeasurement.measured_at.desc())
            .limit(limit)
        )
        return (await self.db.execute(stmt)).scalars().all()

    async def upsert(
        self, user_id: int, entry_id: UUID, data: BodyMeasurementIn, *, commit: bool = True
    ) -> tuple[BodyMeasurement, bool]:
        """Create or replace an entry. Returns (entry, created)."""
        entry = await self.db.get(BodyMeasurement, entry_id)
        if entry is not None and entry.user_id != user_id:
            raise NotFound
        created = entry is None
        if created:
            entry = BodyMeasurement(id=entry_id, user_id=user_id)
            self.db.add(entry)
        for key, value in data.model_dump().items():
            setattr(entry, key, value)
        entry.updated_at = utcnow()
        if commit:
            await self.db.commit()
        return entry, created

    async def delete(self, user_id: int, entry_id: UUID) -> None:
        """Idempotent: deleting a missing entry is not an error."""
        entry = await self.db.get(BodyMeasurement, entry_id)
        if entry is not None and entry.user_id == user_id:
            await self.db.delete(entry)
            await self.db.commit()
