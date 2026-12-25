"""Your own goals: a lift (weight × reps in an exercise) or a body weight."""

import uuid

import pytest

pytestmark = pytest.mark.anyio

URL = "/api/v1/goals"


async def make_exercise(client, h, name="Bench Press") -> str:
    id_ = str(uuid.uuid4())
    r = await client.put(f"/api/v1/exercises/{id_}", json={"name": name, "muscle_group": "chest"}, headers=h)
    assert r.status_code in (200, 201), r.text
    return id_


def lift(exercise_id: str, target: float = 100, **extra) -> dict:
    return {"kind": "lift", "exercise_id": exercise_id, "target": target, "unit": "kg", "start": 80, **extra}


async def test_set_list_edit_and_delete(client, user, make_user):
    h = user["headers"]
    bench = await make_exercise(client, h)
    url = f"{URL}/{uuid.uuid4()}"
    r = await client.put(url, json=lift(bench, deadline="2027-03-31"), headers=h)
    assert r.status_code == 201, r.text
    assert (r.json()["reps"], r.json()["deadline"], r.json()["achieved_at"]) == (1, "2027-03-31", None)
    weight = {"kind": "body_weight", "target": 72, "unit": "kg", "start": 78}
    await client.put(f"{URL}/{uuid.uuid4()}", json=weight, headers=h)
    r = await client.put(url, json=lift(bench, 105, reps=3), headers=h)  # edited
    assert (r.status_code, r.json()["target"], r.json()["reps"], r.json()["deadline"]) == (200, 105, 3, None)
    goals = (await client.get(f"{URL}/", headers=h)).json()
    assert [(g["kind"], g["target"]) for g in goals] == [("lift", 105), ("body_weight", 72)]  # in the order set
    assert goals[1]["reps"] is None

    other = await make_user(email="t1000@example.com")
    assert (await client.get(f"{URL}/", headers=other["headers"])).json() == []
    assert (await client.put(url, json=weight, headers=other["headers"])).status_code == 404
    assert (await client.delete(url, headers=other["headers"])).status_code == 204  # not theirs: no-op
    assert (await client.delete(url, headers=h)).status_code == 204
    assert (await client.delete(url, headers=h)).status_code == 204
    assert len((await client.get(f"{URL}/", headers=h)).json()) == 1


async def test_reached_stays_reached(client, user):
    h = user["headers"]
    url = f"{URL}/{uuid.uuid4()}"
    body = {"kind": "body_weight", "target": 72, "unit": "kg"}
    await client.put(url, json=body, headers=h)
    r = await client.put(url, json=body | {"achieved_at": "2026-12-24T08:00:00Z"}, headers=h)
    assert r.json()["achieved_at"].startswith("2026-12-24T08:00:00")
    # An older copy from another device, sent without the date, doesn't take it back.
    r = await client.put(url, json=body | {"target": 71}, headers=h)
    assert (r.json()["target"], r.json()["achieved_at"][:10]) == (71, "2026-12-24")


async def test_validation(client, user, make_user):
    h = user["headers"]
    bench = await make_exercise(client, h)
    put = lambda body: client.put(f"{URL}/{uuid.uuid4()}", json=body, headers=h)  # noqa: E731
    assert (await put({"kind": "lift", "target": 100, "unit": "kg"})).status_code == 422  # which exercise?
    assert (await put({"kind": "body_weight", "exercise_id": bench, "target": 70, "unit": "kg"})).status_code == 422
    assert (await put(lift(bench, 0))).status_code == 422
    assert (await put(lift(bench, reps=0))).status_code == 422
    assert (await put(lift(bench) | {"unit": "stone"})).status_code == 422
    assert (await put({"kind": "streak", "target": 4, "unit": "kg"})).status_code == 422
    # Someone else's exercise, or none at all.
    theirs = await make_exercise(client, (await make_user(email="t1000@example.com"))["headers"], "Squat")
    r = await put(lift(theirs))
    assert (r.status_code, r.json()["detail"]) == (422, "Exercise not found")
    assert (await put(lift(str(uuid.uuid4())))).status_code == 422


async def test_follow_a_merged_exercise_and_go_with_a_deleted_one(client, user):
    h = user["headers"]
    old = await make_exercise(client, h, "Bench")
    new = await make_exercise(client, h, "Bench Press")
    before = (await client.get("/api/v1/sync/state", headers=h)).json()
    url = f"{URL}/{uuid.uuid4()}"
    await client.put(url, json=lift(old), headers=h)
    after = (await client.get("/api/v1/sync/state", headers=h)).json()
    assert {k for k in after if after[k] != before[k]} == {"goals"}

    r = await client.post(f"/api/v1/exercises/{old}/merge", json={"into": new}, headers=h)
    assert r.status_code == 200, r.text
    assert [g["exercise_id"] for g in (await client.get(f"{URL}/", headers=h)).json()] == [new]

    # Deleting an exercise nothing has logged takes its goals with it.
    assert (await client.delete(f"/api/v1/exercises/{new}", headers=h)).status_code == 204
    assert (await client.get(f"{URL}/", headers=h)).json() == []
