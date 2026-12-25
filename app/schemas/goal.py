from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from app.schemas.common import WeightUnit

GoalKind = Literal["lift", "body_weight"]


class GoalIn(BaseModel):
    kind: GoalKind
    exercise_id: UUID | None = None  # a lift's
    target: float = Field(gt=0, le=2000)
    reps: int | None = Field(default=None, ge=1, le=100)  # a lift's (1 when left out)
    unit: WeightUnit
    start: float | None = Field(default=None, ge=0, le=2000)
    deadline: date | None = None
    achieved_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def _fits_its_kind(self):
        if self.kind == "lift":
            if self.exercise_id is None:
                raise ValueError("A lift goal needs its exercise")
            self.reps = self.reps or 1
        else:
            if self.exercise_id is not None:
                raise ValueError("A body weight goal has no exercise")
            self.reps = None
        return self


class GoalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    kind: GoalKind
    exercise_id: UUID | None
    target: float
    reps: int | None
    unit: WeightUnit
    start: float | None
    deadline: date | None
    achieved_at: datetime | None
    created_at: datetime
    updated_at: datetime
