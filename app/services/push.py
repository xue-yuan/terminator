"""Notifications on the lock screen (Web Push): sent the moment something
happens, so nothing has to wait (a rest timer's alert would, and needs a
delayed sender). Three kinds, each one a device can turn off:

- a friend finished a workout (who, nothing else: the feed's rule)
- someone high-fived one of your workouts
- this week's goal for everyone together was reached

Each is told once (push_events), to everyone's devices but the one who did it.

And one that has to wait: your rest is over. The app says when the rest ends;
QStash (Upstash) calls back then (signed with its keys), and the push goes out.
A rest changed (+15 s) or skipped since replaces the device's `rest_token`, so
the callback for the old one finds no match and sends nothing.
Sending never gets in the way: a push service that fails is logged and
skipped, and one that says a device is gone (404/410) has it forgotten.

Subscriptions come from the browser, but the server then posts to their
endpoint, so only the browsers' own push services are accepted (ALLOWED_HOSTS):
nobody can point the server at another address.

`uv run python -m app.services.push` makes a new VAPID key (VAPID_PRIVATE_KEY).
"""

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import math
import os
from datetime import datetime, timedelta
from functools import lru_cache
from urllib.parse import urlparse
from uuid import uuid4
from zoneinfo import ZoneInfo

import aiohttp
import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid
from pywebpush import WebPushException, webpush_async
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.push import PushEvent, PushSubscription
from app.models.user import User
from app.models.workout import Workout, utcnow
from app.schemas.push import PushSubscriptionIn, RestAlertIn
from app.services.access import members
from app.services.errors import Invalid, NotFound
from app.services.team import TeamService, community_week

log = logging.getLogger(__name__)

# The push services of Safari (iOS and macOS), Chrome and Edge (and Android), Firefox.
ALLOWED_HOSTS = (
    "push.apple.com",
    "fcm.googleapis.com",
    "android.googleapis.com",
    "push.services.mozilla.com",
    "notify.windows.com",
)
# A workout counts as just finished this long after it ended (synced late, from a gym without signal).
JUST_FINISHED = timedelta(hours=6)
TIMEOUT = aiohttp.ClientTimeout(total=8)
URL = "/community"  # where a tap on any of them goes
REST_PATH = "/push/rest/fire"  # QStash calls back here (under API_V1_STR)
LONGEST_REST = timedelta(hours=1)


def allowed_endpoint(url: str) -> bool:
    """An https URL on one of the browsers' push services, on the usual port."""
    try:
        u = urlparse(url)
        port = u.port
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    return (
        u.scheme == "https"
        and port is None
        and not u.username
        and any(host == h or host.endswith(f".{h}") for h in ALLOWED_HOSTS)
    )


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


@lru_cache(maxsize=4)
def _vapid_for(key: str) -> Vapid:
    return Vapid.from_string(private_key=key)


def vapid() -> Vapid | None:
    """The server's VAPID key, or None when notifications aren't set up."""
    key = settings.VAPID_PRIVATE_KEY.strip()
    return _vapid_for(key) if key else None


def public_key() -> str | None:
    """The VAPID public key a browser subscribes with (uncompressed point, url-safe base64)."""
    v = vapid()
    if v is None:
        return None
    return _b64(v.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))


def rest_alerts_ready() -> bool:
    """QStash and the VAPID key are both set up."""
    return bool(settings.QSTASH_TOKEN and settings.QSTASH_CURRENT_SIGNING_KEY and vapid())


def rest_callback_url(base_url: str) -> str:
    """Where QStash calls back: PUBLIC_URL, Vercel's production domain, or this request's address."""
    production = os.environ.get("VERCEL_PROJECT_PRODUCTION_URL")
    root = settings.PUBLIC_URL or (f"https://{production}" if production else base_url)
    return f"{root.rstrip('/')}{settings.API_V1_STR}{REST_PATH}"


async def publish(destination: str, body: dict, not_before: int) -> None:
    """Have QStash post `body` to `destination` at `not_before` (unix seconds)."""
    async with httpx.AsyncClient(timeout=8) as client:
        response = await client.post(
            f"{settings.QSTASH_URL.rstrip('/')}/v2/publish/{destination}",
            headers={
                "Authorization": f"Bearer {settings.QSTASH_TOKEN}",
                "Content-Type": "application/json",
                "Upstash-Not-Before": str(not_before),
                "Upstash-Retries": "1",  # an alert that's late is no use
            },
            content=json.dumps(body),
        )
        response.raise_for_status()


def verify_qstash(signature: str, body: bytes) -> bool:
    """A callback signed by QStash (its current key, or the next one while they
    rotate), for the rest callback, with this very body."""
    for key in (settings.QSTASH_CURRENT_SIGNING_KEY, settings.QSTASH_NEXT_SIGNING_KEY):
        if not key or not signature:
            continue
        try:
            claims = jwt.decode(
                signature,
                key,
                algorithms=["HS256"],
                issuer="Upstash",
                options={"require": ["iss", "sub", "exp", "nbf"]},
                leeway=30,
            )
        except jwt.PyJWTError:
            continue
        if not str(claims["sub"]).endswith(f"{settings.API_V1_STR}{REST_PATH}"):
            return False
        digest = base64.urlsafe_b64encode(hashlib.sha256(body).digest()).decode().rstrip("=")
        return hmac.compare_digest(str(claims.get("body", "")).rstrip("="), digest)
    return False


async def deliver(
    session: aiohttp.ClientSession,
    key: Vapid,
    endpoint: str,
    p256dh: str,
    auth: str,
    data: str,
    ttl: int,
    urgency: str = "normal",
) -> int:
    """Encrypt `data` for one device and hand it to its push service. Returns the
    service's HTTP status (0 when it couldn't be reached)."""
    try:
        response = await webpush_async(
            {"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}},
            data=data,
            vapid_private_key=key,
            vapid_claims={"sub": settings.VAPID_SUBJECT},  # a fresh dict: webpush adds aud and exp to it
            ttl=ttl,
            timeout=TIMEOUT,
            headers={"Urgency": urgency},
            aiohttp_session=session,
        )
        return response.status
    except WebPushException as err:
        status = err.response.status if err.response is not None else 0
        log.warning("push to %s failed: %s", urlparse(endpoint).hostname, status or err)
        return status
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        log.warning("push to %s failed: %r", urlparse(endpoint).hostname, err)
        return 0


def _gone(status: int) -> bool:
    return status in (404, 410)


def _day_word(at: datetime) -> str:
    """'today's', 'yesterday's' or 'your … from Mon 28 Dec' (in the community's time zone)."""
    tz = ZoneInfo(settings.COMMUNITY_TZ)
    day = at.astimezone(tz).date()
    today = utcnow().astimezone(tz).date()
    if day == today:
        return "today's workout"
    if day == today - timedelta(days=1):
        return "yesterday's workout"
    return f"your workout from {day:%a} {day.day} {day:%b}"


def _name(user: User) -> str:
    return (user.full_name or "").strip() or "Someone"


class PushService:
    def __init__(self, db: AsyncSession):
        self.db = db

    # ---- a device's subscription --------------------------------------------------

    async def _find(self, user: User, endpoint: str) -> PushSubscription:
        row = (
            await self.db.execute(
                select(PushSubscription).where(
                    PushSubscription.endpoint == endpoint, PushSubscription.user_id == user.id
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise NotFound
        return row

    async def get(self, user: User, endpoint: str) -> PushSubscription:
        return await self._find(user, endpoint)

    async def subscribe(self, user: User, data: PushSubscriptionIn) -> PushSubscription:
        """Add this device, or update it: its keys, what it's told about, and whose
        it is (a device someone else signed out of becomes yours)."""
        if not allowed_endpoint(data.endpoint):
            raise Invalid("That isn't a push service this app can send to")
        prefs = data.model_dump(include={"friend_workouts", "high_fives", "team_goal", "rest_over"}, exclude_none=True)
        for attempt in range(2):
            row = (
                await self.db.execute(select(PushSubscription).where(PushSubscription.endpoint == data.endpoint))
            ).scalar_one_or_none()
            if row is None:
                row = PushSubscription(endpoint=data.endpoint, user_id=user.id)
                self.db.add(row)
            row.user_id = user.id
            row.p256dh = data.keys.p256dh
            row.auth = data.keys.auth
            for key, value in prefs.items():
                setattr(row, key, value)
            row.updated_at = utcnow()
            try:
                await self.db.commit()
            except IntegrityError:  # the same device, twice at once: the other one won
                await self.db.rollback()
                if attempt:
                    raise
                continue
            await self.db.refresh(row)
            return row
        raise AssertionError("unreachable")

    async def unsubscribe(self, user: User, endpoint: str) -> None:
        await self.db.execute(
            delete(PushSubscription).where(PushSubscription.endpoint == endpoint, PushSubscription.user_id == user.id)
        )
        await self.db.commit()

    async def test(self, user: User, endpoint: str) -> int:
        """A notification to this one device, to see they work. Returns the push service's status."""
        row = await self._find(user, endpoint)
        key = vapid()
        if key is None:
            raise Invalid("Notifications aren't set up on the server")
        payload = {"title": "Notifications are on", "body": "This is how Terminator will let you know.", "url": "/profile", "tag": "test"}
        async with aiohttp.ClientSession(timeout=TIMEOUT) as session:
            status = await deliver(session, key, row.endpoint, row.p256dh, row.auth, json.dumps(payload), 300)
        if _gone(status):
            await self.unsubscribe(user, endpoint)
        return status

    # ---- the rest timer -------------------------------------------------------------

    async def schedule_rest(self, user: User, data: RestAlertIn, base_url: str) -> None:
        """Tell this device when its rest is over (replacing any rest it had going)."""
        row = await self._find(user, data.endpoint)
        if not rest_alerts_ready():
            raise Invalid("Rest alerts aren't set up on the server")
        if not row.rest_over:
            return
        now = utcnow()
        if data.ends_at > now + LONGEST_REST:
            raise Invalid("That rest is too long")
        row.rest_token = uuid4() if data.ends_at > now + timedelta(seconds=1) else None
        await self.db.commit()
        if row.rest_token is None:  # over already
            return
        await publish(
            rest_callback_url(base_url),
            {"device": row.id, "token": str(row.rest_token), "title": data.title, "body": data.body},
            math.ceil(data.ends_at.timestamp()),
        )

    async def cancel_rest(self, user: User, endpoint: str) -> None:
        """The rest was skipped, or the app is showing it end: no alert."""
        try:
            row = await self._find(user, endpoint)
        except NotFound:
            return
        row.rest_token = None
        await self.db.commit()

    async def fire_rest(self, body: dict) -> str:
        """QStash's callback: send the alert if it's for the rest still under way."""
        device = body.get("device")
        row = await self.db.get(PushSubscription, device) if isinstance(device, int) else None
        key = vapid()
        if row is None or row.rest_token is None or str(row.rest_token) != body.get("token") or key is None:
            return "stale"
        row.rest_token = None
        await self.db.commit()
        payload = {
            "title": str(body.get("title") or "Rest is over")[:100],
            "body": str(body.get("body") or "")[:200],
            "url": "/session",
            "tag": "rest",
        }
        async with aiohttp.ClientSession(timeout=TIMEOUT) as session:
            status = await deliver(
                session, key, row.endpoint, row.p256dh, row.auth, json.dumps(payload), 60, urgency="high"
            )
        if _gone(status):
            await self.db.execute(delete(PushSubscription).where(PushSubscription.id == row.id))
            await self.db.commit()
        return "sent" if 200 <= status < 300 else f"failed {status}"

    # ---- sending ------------------------------------------------------------------

    async def _devices(self, user_ids: list[int], kind: str) -> list[PushSubscription]:
        if not user_ids:
            return []
        return list(
            (
                await self.db.execute(
                    select(PushSubscription).where(
                        PushSubscription.user_id.in_(user_ids), getattr(PushSubscription, kind).is_(True)
                    )
                )
            ).scalars()
        )

    async def _first(self, kind: str, key: str) -> bool:
        """Note that this was told about; False when it already was."""
        new = await self.db.scalar(
            insert(PushEvent).values(kind=kind, key=key).on_conflict_do_nothing().returning(PushEvent.kind)
        )
        await self.db.commit()
        return new is not None

    async def _send(self, devices: list[PushSubscription], payload: dict, ttl: int) -> None:
        key = vapid()
        if key is None or not devices:
            return
        data = json.dumps(payload)
        async with aiohttp.ClientSession(timeout=TIMEOUT) as session:
            statuses = await asyncio.gather(
                *(deliver(session, key, d.endpoint, d.p256dh, d.auth, data, ttl) for d in devices)
            )
        gone = [d.id for d, status in zip(devices, statuses, strict=True) if _gone(status)]
        if gone:
            await self.db.execute(delete(PushSubscription).where(PushSubscription.id.in_(gone)))
            await self.db.commit()

    # ---- what happened --------------------------------------------------------------

    async def workout_created(self, user: User, workout: Workout) -> None:
        """A workout reached the server for the first time: tell the others it was
        finished (when it just was), and that the week's goal was reached (when
        this one made the count). Never raises: the workout is saved already."""
        if vapid() is None:
            return
        try:
            people = await members(self.db)
            if user.id not in {u.id for u in people}:
                return
            others = [u.id for u in people if u.id != user.id]
            finished = workout.performed_at + timedelta(seconds=workout.duration_seconds or 0)
            now = utcnow()
            if now - JUST_FINISHED <= finished <= now + timedelta(hours=1):
                devices = await self._devices(others, "friend_workouts")
                if devices and await self._first("workout", str(workout.uuid)):
                    await self._send(
                        devices,
                        {
                            "title": f"{_name(user)} finished a workout",
                            "body": "Tap to send a high-five.",
                            "url": URL,
                            "tag": f"workout-{workout.uuid}",
                        },
                        ttl=int(JUST_FINISHED.total_seconds()),
                    )
            await self._team_goal(user, workout, others)
        except Exception:
            log.exception("couldn't send the notifications for workout %s", workout.uuid)

    async def _team_goal(self, user: User, workout: Workout, others: list[int]) -> None:
        """This week's goal, reached by this workout: its count is exactly the target
        now (one more than before). A week already past its goal says nothing."""
        if community_week(workout.performed_at) != community_week():
            return
        devices = await self._devices(others, "team_goal")
        if not devices:
            return
        week, _ = await TeamService(self.db).this_week(user.id)
        if not (week.reached and week.total == week.target):
            return
        if not await self._first("team_goal", week.start.isoformat()):
            return
        await self._send(
            devices,
            {
                "title": "This week's goal is reached!",
                "body": f"{week.target} workouts between you, together. Nice work, everyone.",
                "url": URL,
                "tag": f"team-{week.start.isoformat()}",
            },
            ttl=24 * 3600,
        )

    async def high_fived(self, me: User, workout: Workout) -> None:
        """`me` high-fived `workout`: tell its owner (once, even if it's taken back and given again)."""
        if vapid() is None:
            return
        try:
            devices = await self._devices([workout.user_id], "high_fives")
            if not devices or not await self._first("high_five", f"{workout.uuid}:{me.id}"):
                return
            await self._send(
                devices,
                {
                    "title": f"{_name(me)} high-fived you",
                    "body": f"On {_day_word(workout.performed_at)}.",
                    "url": URL,
                    "tag": f"high-five-{workout.uuid}",
                },
                ttl=24 * 3600,
            )
        except Exception:
            log.exception("couldn't send the high-five notification for workout %s", workout.uuid)


if __name__ == "__main__":
    # A new VAPID key: VAPID_PRIVATE_KEY for the backend's environment.
    from cryptography.hazmat.primitives.asymmetric import ec

    private = ec.generate_private_key(ec.SECP256R1())
    raw = private.private_numbers().private_value.to_bytes(32, "big")
    print(f"VAPID_PRIVATE_KEY={_b64(raw)}")
    print(f"public key: {_b64(private.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))}")
