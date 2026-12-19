from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, StringConstraints, field_validator

from app.schemas.common import LogType, Name
from app.schemas.exercise import MuscleGroup, file_legacy_group


def _blank_to_none(value: object) -> object:
    """Trim; collapse runs of spaces (aka is space-separated); "" means none."""
    if isinstance(value, str):
        value = " ".join(value.split())
        return value or None
    return value


def _optional(max_length: int):
    return Annotated[
        Annotated[str, StringConstraints(max_length=max_length)] | None, BeforeValidator(_blank_to_none)
    ]


# A demo animation the frontend bundles, by its four-digit id (src/lib/demos.js).
DemoId = Annotated[Annotated[str, StringConstraints(pattern=r"^\d{4}$")] | None, BeforeValidator(_blank_to_none)]


class CatalogIn(BaseModel):
    """An entry of the built-in exercise library (admins only).

    Leaving `demo` out keeps the entry's demo (an older app doesn't send it);
    null removes it.
    """

    name: Name
    zh: _optional(100) = None
    aka: _optional(300) = None
    muscle_group: MuscleGroup
    log_type: LogType = "reps"
    demo: DemoId = None

    _legacy = field_validator("muscle_group", mode="before")(file_legacy_group)


class CatalogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    zh: str | None
    aka: str | None
    muscle_group: MuscleGroup
    log_type: LogType
    demo: str | None

    _legacy = field_validator("muscle_group", mode="before")(file_legacy_group)
