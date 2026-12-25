from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

LengthUnit = Literal["cm", "in"]
Length = Annotated[float, Field(gt=0, le=400)] | None


class BodyMeasurementIn(BaseModel):
    measured_at: AwareDatetime
    unit: LengthUnit
    waist: Length = None
    chest: Length = None
    arm: Length = None
    thigh: Length = None

    @model_validator(mode="after")
    def _something_measured(self):
        if all(v is None for v in (self.waist, self.chest, self.arm, self.thigh)):
            raise ValueError("Measure at least one place")
        return self


class BodyMeasurementOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    measured_at: datetime
    unit: LengthUnit
    waist: float | None
    chest: float | None
    arm: float | None
    thigh: float | None
    updated_at: datetime
