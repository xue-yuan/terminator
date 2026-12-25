"""Tape measurements (waist, chest, arm, thigh), logged like weigh-ins."""

import uuid

import pytest

pytestmark = pytest.mark.anyio

URL = "/api/v1/body-measurements"


def entry(day: int, unit: str = "cm", **sites) -> dict:
    return {"measured_at": f"2026-12-{day:02d}T07:30:00Z", "unit": unit, **sites}


async def test_upsert_list_and_delete(client, user, make_user):
    h = user["headers"]
    url = f"{URL}/{uuid.uuid4()}"
    r = await client.put(url, json=entry(1, waist=82.5, arm=36), headers=h)
    assert r.status_code == 201, r.text
    assert (r.json()["waist"], r.json()["chest"], r.json()["arm"]) == (82.5, None, 36)
    r = await client.put(url, json=entry(1, waist=82), headers=h)  # corrected: replaced as a whole
    assert (r.status_code, r.json()["waist"], r.json()["arm"]) == (200, 82, None)
    await client.put(f"{URL}/{uuid.uuid4()}", json=entry(8, "in", chest=40.5), headers=h)
    assert [(e["unit"], e["waist"], e["chest"]) for e in (await client.get(f"{URL}/", headers=h)).json()] == [
        ("in", None, 40.5),
        ("cm", 82, None),
    ]  # newest first

    other = await make_user(email="t1000@example.com")
    assert (await client.get(f"{URL}/", headers=other["headers"])).json() == []
    assert (await client.put(url, json=entry(2, waist=70), headers=other["headers"])).status_code == 404
    assert (await client.delete(url, headers=other["headers"])).status_code == 204  # not theirs: no-op
    assert (await client.delete(url, headers=h)).status_code == 204
    assert (await client.delete(url, headers=h)).status_code == 204
    assert len((await client.get(f"{URL}/", headers=h)).json()) == 1


@pytest.mark.parametrize(
    "bad",
    [entry(1), entry(1, waist=0), entry(1, "mm", waist=80), {"unit": "cm", "waist": 80}],
    ids=["nothing-measured", "zero", "unit", "no-time"],
)
async def test_validation(client, user, bad):
    assert (await client.put(f"{URL}/{uuid.uuid4()}", json=bad, headers=user["headers"])).status_code == 422


async def test_in_backups_and_sync_state(client, user, make_user):
    h = user["headers"]
    before = (await client.get("/api/v1/sync/state", headers=h)).json()
    await client.put(f"{URL}/{uuid.uuid4()}", json=entry(3, waist=80, thigh=58), headers=h)
    after = (await client.get("/api/v1/sync/state", headers=h)).json()
    assert {k for k in after if after[k] != before[k]} == {"body_measurements"}

    backup = (await client.get("/api/v1/export", headers=h)).json()
    assert [(m["waist"], m["thigh"]) for m in backup["body_measurements"]] == [(80, 58)]
    other = await make_user(email="t1000@example.com")
    r = await client.post("/api/v1/import", json=backup, headers=other["headers"])
    assert r.json()["body_measurements"] == 1
    mine, theirs = (await client.get(f"{URL}/", headers=h)).json(), (await client.get(f"{URL}/", headers=other["headers"])).json()
    assert [(m["waist"], m["thigh"]) for m in theirs] == [(80, 58)]
    assert mine[0]["id"] != theirs[0]["id"]  # their own copy
    # An older backup has no measurements at all.
    del backup["body_measurements"]
    assert (await client.post("/api/v1/import", json=backup, headers=other["headers"])).json()["body_measurements"] == 0
