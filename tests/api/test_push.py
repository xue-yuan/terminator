"""Notifications (Web Push): devices signing up, what they're told about, and
the pushes themselves (encrypted for the device, signed with the VAPID key)."""

import base64
import json
import os
import uuid
from datetime import UTC, datetime, timedelta

import aiohttp
import http_ece
import jwt
import pytest
from aiohttp import web
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from app.core.config import settings
from app.services import push

pytestmark = pytest.mark.anyio

URL = "/api/v1/push"


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


SERVER_KEY = ec.generate_private_key(ec.SECP256R1())
SERVER_RAW = b64(SERVER_KEY.private_numbers().private_value.to_bytes(32, "big"))


@pytest.fixture
def vapid(monkeypatch):
    monkeypatch.setattr(settings, "VAPID_PRIVATE_KEY", SERVER_RAW)


class Sent(list):
    status = 201

    def __init__(self):
        super().__init__()
        self.urgency = []


@pytest.fixture
def sent_list(monkeypatch, vapid):
    out = Sent()

    async def fake(session, key, endpoint, p256dh, auth, data, ttl, urgency="normal"):
        out.append((endpoint, json.loads(data), ttl))
        out.urgency.append(urgency)
        return out.status

    monkeypatch.setattr(push, "deliver", fake)
    return out


def device(name: str) -> dict:
    return {
        "endpoint": f"https://web.push.apple.com/{name}",
        "keys": {"p256dh": b64(os.urandom(65)), "auth": b64(os.urandom(16))},
    }


async def subscribe(client, h, name: str, **prefs) -> dict:
    r = await client.put(f"{URL}/subscription", json=device(name) | prefs, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


async def train(client, h, at: datetime, duration: int | None = 60, workout_id: str | None = None) -> str:
    workout_id = workout_id or str(uuid.uuid4())
    body = {
        "name": "W",
        "performed_at": at.isoformat(),
        "duration_seconds": duration,
        "items": [{"exercise_name": "Squat", "sets": [{"weight": 100, "reps": 5}]}],
    }
    r = await client.put(f"/api/v1/workouts/{workout_id}", json=body, headers=h)
    assert r.status_code in (200, 201), r.text
    return workout_id


def now() -> datetime:
    return datetime.now(UTC) - timedelta(minutes=2)


async def test_the_key_and_devices(client, user, make_user, monkeypatch):
    h = user["headers"]
    assert (await client.get(f"{URL}/key", headers=h)).json() == {"public_key": None, "rest_alerts": False}  # not set up
    monkeypatch.setattr(settings, "VAPID_PRIVATE_KEY", SERVER_RAW)
    key = (await client.get(f"{URL}/key", headers=h)).json()["public_key"]
    assert unb64(key) == SERVER_KEY.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )

    phone = await subscribe(client, h, "phone")
    assert phone == {
        "endpoint": "https://web.push.apple.com/phone",
        "friend_workouts": True,
        "high_fives": True,
        "team_goal": True,
        "rest_over": True,
    }
    # Turning one off leaves the others as they are.
    changed = await subscribe(client, h, "phone", high_fives=False)
    assert (changed["friend_workouts"], changed["high_fives"]) == (True, False)
    params = {"endpoint": "https://web.push.apple.com/phone"}
    assert (await client.get(f"{URL}/subscription", params=params, headers=h)).json()["high_fives"] is False

    # Only the browsers' push services: the server would post to anything else.
    for endpoint in ("https://example.com/x", "http://web.push.apple.com/x", "https://web.push.apple.com:444/x"):
        r = await client.put(f"{URL}/subscription", json=device("x") | {"endpoint": endpoint}, headers=h)
        assert r.status_code == 422, endpoint

    # Someone else signs in on the device: it's theirs now.
    kyle = await make_user(email="kyle@example.com", name="Kyle Reese")
    await subscribe(client, kyle["headers"], "phone")
    assert (await client.get(f"{URL}/subscription", params=params, headers=h)).status_code == 404
    assert (await client.delete(f"{URL}/subscription", params=params, headers=h)).status_code == 204  # not mine: nothing
    assert (await client.get(f"{URL}/subscription", params=params, headers=kyle["headers"])).status_code == 200
    assert (await client.delete(f"{URL}/subscription", params=params, headers=kyle["headers"])).status_code == 204
    assert (await client.get(f"{URL}/subscription", params=params, headers=kyle["headers"])).status_code == 404


async def test_a_friend_finished_a_workout(client, make_user, sent_list):
    sarah = await make_user()
    kyle = await make_user(email="kyle@example.com", name="Kyle Reese")
    await subscribe(client, sarah["headers"], "sarah-phone")
    await subscribe(client, kyle["headers"], "kyle-phone")

    workout = await train(client, kyle["headers"], now())
    assert [(e, p["title"], p["url"]) for e, p, _ in sent_list] == [
        ("https://web.push.apple.com/sarah-phone", "Kyle Reese finished a workout", "/community")
    ]  # not Kyle himself
    assert sent_list[0][2] == 6 * 3600

    sent_list.clear()
    await train(client, kyle["headers"], now(), workout_id=workout)  # an edit
    await train(client, kyle["headers"], now() - timedelta(days=8))  # an old one, synced late
    assert sent_list == []
    await client.delete(f"/api/v1/workouts/{workout}", headers=kyle["headers"])
    await train(client, kyle["headers"], now(), workout_id=workout)  # the same one again
    assert sent_list == []

    await subscribe(client, sarah["headers"], "sarah-phone", friend_workouts=False)
    await train(client, kyle["headers"], now())
    assert [p["tag"] for _, p, _ in sent_list if p["tag"].startswith("workout")] == []


async def test_a_high_five(client, make_user, sent_list):
    sarah = await make_user()
    kyle = await make_user(email="kyle@example.com", name="Kyle Reese")
    workout = await train(client, kyle["headers"], now())
    await subscribe(client, kyle["headers"], "kyle-phone")
    url = f"/api/v1/community/feed/{workout}/high-five"
    assert (await client.put(url, headers=sarah["headers"])).status_code == 204
    assert [(e, p["title"], p["body"]) for e, p, _ in sent_list] == [
        ("https://web.push.apple.com/kyle-phone", "Sarah Connor high-fived you", "On today's workout.")
    ]
    # Taken back and given again: told once.
    await client.delete(url, headers=sarah["headers"])
    await client.put(url, headers=sarah["headers"])
    assert len(sent_list) == 1


async def test_the_weeks_goal_reached(client, make_user, sent_list):
    sarah = await make_user()
    kyle = await make_user(email="kyle@example.com", name="Kyle Reese")
    await subscribe(client, sarah["headers"], "sarah-phone", friend_workouts=False)
    await subscribe(client, kyle["headers"], "kyle-phone", friend_workouts=False)

    def goals():
        return [(e, p["title"]) for e, p, _ in sent_list if p["tag"].startswith("team")]

    # The first week: the goal is 3 workouts.
    await train(client, kyle["headers"], now() - timedelta(minutes=2))
    await train(client, kyle["headers"], now() - timedelta(minutes=1))
    assert goals() == []
    await train(client, sarah["headers"], now())  # the third: Kyle hears of it, Sarah made it
    assert goals() == [("https://web.push.apple.com/kyle-phone", "This week's goal is reached!")]
    await train(client, kyle["headers"], now())  # past the goal: nothing more
    assert len(goals()) == 1


async def test_a_device_that_is_gone_is_forgotten(client, make_user, sent_list):
    sarah = await make_user()
    kyle = await make_user(email="kyle@example.com", name="Kyle Reese")
    await subscribe(client, sarah["headers"], "sarah-phone")
    sent_list.status = 410
    await train(client, kyle["headers"], now())
    params = {"endpoint": "https://web.push.apple.com/sarah-phone"}
    assert (await client.get(f"{URL}/subscription", params=params, headers=sarah["headers"])).status_code == 404


async def test_a_test_notification(client, user, sent_list):
    h = user["headers"]
    await subscribe(client, h, "phone")
    body = {"endpoint": "https://web.push.apple.com/phone"}
    assert (await client.post(f"{URL}/test", json=body, headers=h)).status_code == 204
    assert sent_list[0][1]["title"] == "Notifications are on"
    sent_list.status = 500
    assert (await client.post(f"{URL}/test", json=body, headers=h)).status_code == 502
    sent_list.status = 410
    assert (await client.post(f"{URL}/test", json=body, headers=h)).status_code == 410
    assert (await client.post(f"{URL}/test", json=body, headers=h)).status_code == 404  # forgotten


async def test_a_push_is_encrypted_for_the_device_and_signed(vapid):
    """A real push to a stand-in push service: the device can decrypt it, and the
    VAPID token is signed with the server's key for that push service."""
    got = {}

    async def receive(request: web.Request) -> web.Response:
        got["headers"] = {k.lower(): v for k, v in request.headers.items()}
        got["body"] = await request.read()
        return web.Response(status=201)

    app = web.Application()
    app.router.add_post("/push/abc", receive)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        device_key = ec.generate_private_key(ec.SECP256R1())
        device_public = device_key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        auth = os.urandom(16)
        payload = {"title": "Kyle Reese finished a workout", "body": "Tap to send a high-five.", "url": "/community"}
        async with aiohttp.ClientSession() as session:
            status = await push.deliver(
                session,
                push.vapid(),
                f"http://127.0.0.1:{port}/push/abc",
                b64(device_public),
                b64(auth),
                json.dumps(payload),
                3600,
            )
    finally:
        await runner.cleanup()

    assert status == 201
    h = got["headers"]
    assert (h["content-encoding"], h["ttl"], h["urgency"]) == ("aes128gcm", "3600", "normal")
    plain = http_ece.decrypt(got["body"], private_key=device_key, auth_secret=auth, version="aes128gcm")
    assert json.loads(plain) == payload

    scheme, _, params = h["authorization"].partition(" ")
    assert scheme == "vapid"
    parts = dict(p.split("=", 1) for p in params.split(","))
    assert unb64(parts["k"]) == SERVER_KEY.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    claims = jwt.decode(parts["t"], SERVER_KEY.public_key(), algorithms=["ES256"], audience=f"http://127.0.0.1:{port}")
    assert claims["sub"] == settings.VAPID_SUBJECT
    assert claims["exp"] > datetime.now(UTC).timestamp()


# ---- the rest timer (QStash calls back when it's over) -----------------------------------

SIGNING = "sig_test_current_0123456789abcdef"
NEXT = "sig_test_next_0123456789abcdefgh"


@pytest.fixture
def qstash(monkeypatch, sent_list):
    """QStash set up; what's published to it lands in the returned list: (destination, body, not_before)."""
    monkeypatch.setattr(settings, "QSTASH_TOKEN", "token")
    monkeypatch.setattr(settings, "QSTASH_CURRENT_SIGNING_KEY", SIGNING)
    monkeypatch.setattr(settings, "QSTASH_NEXT_SIGNING_KEY", NEXT)
    monkeypatch.setattr(settings, "PUBLIC_URL", "https://api.example.com")
    published = []

    async def fake(destination, body, not_before):
        published.append((destination, body, not_before))

    monkeypatch.setattr(push, "publish", fake)
    return published


def signed(body: bytes, key: str = SIGNING, sub: str = "https://api.example.com/api/v1/push/rest/fire", **claims) -> str:
    now = int(datetime.now(UTC).timestamp())
    digest = base64.urlsafe_b64encode(__import__("hashlib").sha256(body).digest()).decode()
    return jwt.encode(
        {"iss": "Upstash", "sub": sub, "iat": now, "nbf": now, "exp": now + 300, "jti": "x", "body": digest} | claims,
        key,
        algorithm="HS256",
    )


async def fire(client, body: dict, **sign) -> tuple[int, dict]:
    raw = json.dumps(body).encode()
    r = await client.post(f"{URL}/rest/fire", content=raw, headers={"Upstash-Signature": signed(raw, **sign)})
    return r.status_code, (r.json() if r.status_code == 200 else {})


async def test_rest_is_over(client, user, qstash, sent_list):
    h = user["headers"]
    assert (await client.get(f"{URL}/key", headers=h)).json()["rest_alerts"] is True
    await subscribe(client, h, "phone")
    ends = datetime.now(UTC) + timedelta(seconds=90)
    body = {"endpoint": "https://web.push.apple.com/phone", "ends_at": ends.isoformat(), "body": "Bench Press · Set 3"}
    assert (await client.put(f"{URL}/rest", json=body, headers=h)).status_code == 204
    destination, message, not_before = qstash[0]
    assert destination == "https://api.example.com/api/v1/push/rest/fire"
    assert not_before == int(ends.timestamp()) + 1 or not_before == int(ends.timestamp())
    assert set(message) == {"device", "token", "title", "body"}

    # +15 s: a new callback; the old one, when it comes, is ignored.
    later = {**body, "ends_at": (ends + timedelta(seconds=15)).isoformat()}
    assert (await client.put(f"{URL}/rest", json=later, headers=h)).status_code == 204
    assert await fire(client, message) == (200, {"result": "stale"})
    assert sent_list == []
    assert await fire(client, qstash[1][1]) == (200, {"result": "sent"})
    assert [(p["title"], p["body"], p["url"]) for _, p, _ in sent_list] == [("Rest is over", "Bench Press · Set 3", "/session")]
    assert (sent_list[0][2], sent_list.urgency) == (60, ["high"])
    assert await fire(client, qstash[1][1]) == (200, {"result": "stale"})  # once

    # Skipped: nothing.
    await client.put(f"{URL}/rest", json=body, headers=h)
    params = {"endpoint": body["endpoint"]}
    assert (await client.delete(f"{URL}/rest", params=params, headers=h)).status_code == 204
    assert await fire(client, qstash[-1][1]) == (200, {"result": "stale"})
    assert len(sent_list) == 1

    # Turned off on this device: nothing is even scheduled.
    await subscribe(client, h, "phone", rest_over=False)
    await client.put(f"{URL}/rest", json=body, headers=h)
    assert len(qstash) == 3


async def test_only_qstash_can_call_back(client, user, qstash, sent_list):
    h = user["headers"]
    await subscribe(client, h, "phone")
    ends = datetime.now(UTC) + timedelta(seconds=60)
    await client.put(f"{URL}/rest", json={"endpoint": "https://web.push.apple.com/phone", "ends_at": ends.isoformat()}, headers=h)
    message = qstash[0][1]
    raw = json.dumps(message).encode()
    for headers in (
        {},
        {"Upstash-Signature": "nonsense"},
        {"Upstash-Signature": signed(raw, key="sig_someone_elses_key_0123456789")},
        {"Upstash-Signature": signed(b"another body")},
        {"Upstash-Signature": signed(raw, sub="https://api.example.com/api/v1/somewhere-else")},
        {"Upstash-Signature": signed(raw, iss="Someone")},
        {"Upstash-Signature": signed(raw, exp=int(datetime.now(UTC).timestamp()) - 3600)},
    ):
        r = await client.post(f"{URL}/rest/fire", content=raw, headers=headers)
        assert r.status_code == 401, headers
    assert sent_list == []
    # Signed with the next key (while QStash rotates them): fine.
    assert await fire(client, message, key=NEXT) == (200, {"result": "sent"})


async def test_rest_alerts_need_qstash(client, user, sent_list):
    h = user["headers"]
    await subscribe(client, h, "phone")
    assert (await client.get(f"{URL}/key", headers=h)).json()["rest_alerts"] is False
    body = {"endpoint": "https://web.push.apple.com/phone", "ends_at": (datetime.now(UTC) + timedelta(seconds=60)).isoformat()}
    assert (await client.put(f"{URL}/rest", json=body, headers=h)).status_code == 422
    r = await client.post(f"{URL}/rest/fire", content=b"{}", headers={"Upstash-Signature": signed(b"{}")})
    assert r.status_code == 401  # no signing key: nobody's calls count
