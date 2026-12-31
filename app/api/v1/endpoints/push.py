import json

import httpx
from fastapi import APIRouter, Header, HTTPException, Query, Request, status

from app.api.deps import CurrentUser, PushSvc
from app.schemas.push import PushKey, PushSubscriptionIn, PushSubscriptionOut, PushTest, RestAlertIn
from app.services.errors import Invalid, NotFound
from app.services.push import public_key, rest_alerts_ready, verify_qstash

router = APIRouter()

NOT_FOUND = HTTPException(status_code=404, detail="This device isn't signed up for notifications")


@router.get("/key", response_model=PushKey)
async def read_key(user: CurrentUser) -> PushKey:
    """The key a browser subscribes with; null when notifications aren't set up."""
    return PushKey(public_key=public_key(), rest_alerts=rest_alerts_ready())


@router.put("/subscription", response_model=PushSubscriptionOut)
async def put_subscription(data: PushSubscriptionIn, user: CurrentUser, service: PushSvc) -> PushSubscriptionOut:
    """Sign this device up for notifications, or change what it's told about."""
    try:
        row = await service.subscribe(user, data)
    except Invalid as err:
        raise HTTPException(status_code=422, detail=str(err)) from None
    return PushSubscriptionOut.model_validate(row, from_attributes=True)


@router.get("/subscription", response_model=PushSubscriptionOut)
async def read_subscription(user: CurrentUser, service: PushSvc, endpoint: str = Query(max_length=2000)) -> PushSubscriptionOut:
    try:
        row = await service.get(user, endpoint)
    except NotFound:
        raise NOT_FOUND from None
    return PushSubscriptionOut.model_validate(row, from_attributes=True)


@router.delete("/subscription", status_code=status.HTTP_204_NO_CONTENT)
async def delete_subscription(user: CurrentUser, service: PushSvc, endpoint: str = Query(max_length=2000)) -> None:
    """No more notifications on this device. Idempotent."""
    await service.unsubscribe(user, endpoint)


@router.post("/test", status_code=status.HTTP_204_NO_CONTENT)
async def send_test(data: PushTest, user: CurrentUser, service: PushSvc) -> None:
    """A notification to this device now. 410: the device is no longer signed up (sign up again)."""
    try:
        sent = await service.test(user, data.endpoint)
    except NotFound:
        raise NOT_FOUND from None
    except Invalid as err:
        raise HTTPException(status_code=503, detail=str(err)) from None
    if sent in (404, 410):
        raise HTTPException(status_code=410, detail="This device is no longer signed up for notifications")
    if not 200 <= sent < 300:
        raise HTTPException(status_code=502, detail="The notification couldn't be sent. Try again in a moment.")


@router.put("/rest", status_code=status.HTTP_204_NO_CONTENT)
async def put_rest(data: RestAlertIn, request: Request, user: CurrentUser, service: PushSvc) -> None:
    """A rest under way on this device: a notification when it's over (replaces the one before)."""
    try:
        await service.schedule_rest(user, data, str(request.base_url))
    except NotFound:
        raise NOT_FOUND from None
    except Invalid as err:
        raise HTTPException(status_code=422, detail=str(err)) from None
    except httpx.HTTPError:
        raise HTTPException(status_code=502, detail="The rest alert couldn't be set") from None


@router.delete("/rest", status_code=status.HTTP_204_NO_CONTENT)
async def delete_rest(user: CurrentUser, service: PushSvc, endpoint: str = Query(max_length=2000)) -> None:
    """No alert for this device's rest (skipped, or the app shows it ending). Idempotent."""
    await service.cancel_rest(user, endpoint)


@router.post("/rest/fire", include_in_schema=False)
async def fire_rest(request: Request, service: PushSvc, upstash_signature: str = Header("")) -> dict:
    """QStash calls back when a rest is over; only its signed calls count."""
    body = await request.body()
    if not verify_qstash(upstash_signature, body):
        raise HTTPException(status_code=401, detail="Not signed by QStash")
    try:
        message = json.loads(body)
    except ValueError:
        raise HTTPException(status_code=400, detail="Not JSON") from None
    # Always 200 once it's QStash's: retrying a late alert helps nobody.
    return {"result": await service.fire_rest(message if isinstance(message, dict) else {})}
