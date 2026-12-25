from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.exercise import Exercise
from app.models.goal import Goal
from app.models.workout import utcnow
from app.schemas.goal import GoalIn
from app.services.errors import Invalid, NotFound


class GoalService:
    """Your own targets (app/models/goal.py), upserted by client id like weigh-ins."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def list(self, user_id: int) -> Sequence[Goal]:
        """Oldest first: the order they were set in."""
        stmt = select(Goal).where(Goal.user_id == user_id).order_by(Goal.created_at, Goal.id)
        return (await self.db.execute(stmt)).scalars().all()

    async def upsert(self, user_id: int, goal_id: UUID, data: GoalIn) -> tuple[Goal, bool]:
        """Create or replace a goal. Returns (goal, created). Raises Invalid for
        an exercise that isn't yours. Once reached, a goal stays reached."""
        goal = await self.db.get(Goal, goal_id)
        if goal is not None and goal.user_id != user_id:
            raise NotFound
        if data.exercise_id is not None:
            exercise = await self.db.get(Exercise, data.exercise_id)
            if exercise is None or exercise.user_id != user_id:
                raise Invalid("Exercise not found")
        created = goal is None
        if created:
            goal = Goal(id=goal_id, user_id=user_id)
            self.db.add(goal)
        reached = goal.achieved_at
        for key, value in data.model_dump().items():
            setattr(goal, key, value)
        if reached is not None and goal.achieved_at is None:
            goal.achieved_at = reached
        goal.updated_at = utcnow()
        await self.db.commit()
        return goal, created

    async def delete(self, user_id: int, goal_id: UUID) -> None:
        """Idempotent."""
        goal = await self.db.get(Goal, goal_id)
        if goal is not None and goal.user_id == user_id:
            await self.db.delete(goal)
            await self.db.commit()
