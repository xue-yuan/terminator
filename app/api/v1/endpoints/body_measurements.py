from uuid import UUID

from fastapi import APIRouter, HTTPException, Response, status

from app.api.deps import BodyMeasurementSvc, CurrentUser
from app.models.body_measurement import BodyMeasurement
from app.schemas.body_measurement import BodyMeasurementIn, BodyMeasurementOut
from app.services.errors import NotFound

router = APIRouter()


@router.get("/", response_model=list[BodyMeasurementOut])
async def list_body_measurements(user: CurrentUser, service: BodyMeasurementSvc):
    """Your tape measurements, newest first."""
    return await service.list(user.id)


@router.put("/{entry_id}", response_model=BodyMeasurementOut, responses={201: {"description": "Created"}})
async def put_body_measurement(
    entry_id: UUID, data: BodyMeasurementIn, user: CurrentUser, service: BodyMeasurementSvc, response: Response
) -> BodyMeasurement:
    """Create or replace measurements by their client-generated id. Safe to retry."""
    try:
        entry, created = await service.upsert(user.id, entry_id, data)
    except NotFound:
        raise HTTPException(status_code=404, detail="Measurements not found") from None
    if created:
        response.status_code = status.HTTP_201_CREATED
    return entry


@router.delete("/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_body_measurement(entry_id: UUID, user: CurrentUser, service: BodyMeasurementSvc) -> None:
    """Idempotent."""
    await service.delete(user.id, entry_id)
