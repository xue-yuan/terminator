"""A week's, month's or year's training in review (GET /recap)."""

import uuid
from datetime import UTC, date, datetime

import pytest

from types import SimpleNamespace as NS

from app.services.recap import _lifts, period_bounds, week_streak

pytestmark = pytest.mark.anyio

URL = "/api/v1/recap"


async def put_workout(client, h, at: str, items: list[dict], duration: int = 3600) -> str:
    id_ = str(uuid.uuid4())
    body = {"name": "W", "performed_at": at, "duration_seconds": duration, "items": items}
    r = await client.put(f"/api/v1/workouts/{id_}", json=body, headers=h)
    assert r.status_code in (200, 201), r.text
    return id_


def bench(*sets: tuple[float, int], unit: str = "kg") -> dict:
    return {"exercise_name": "Bench Press", "weight_unit": unit, "sets": [{"weight": w, "reps": r} for w, r in sets]}


def test_period_bounds():
    # 2026-11-18 is a Wednesday.
    assert period_bounds("week", date(2026, 11, 18)) == (date(2026, 11, 16), date(2026, 11, 23), date(2026, 11, 9))
    assert period_bounds("month", date(2026, 11, 18)) == (date(2026, 11, 1), date(2026, 12, 1), date(2026, 10, 1))
    assert period_bounds("month", date(2027, 1, 31)) == (date(2027, 1, 1), date(2027, 2, 1), date(2026, 12, 1))
    assert period_bounds("year", date(2026, 12, 31)) == (date(2026, 1, 1), date(2027, 1, 1), date(2025, 1, 1))


def test_the_lifts_that_gained_the_most_kilos_lead():
    ids = {"Raise": uuid.uuid4(), "Squat": uuid.uuid4()}

    def w(*items):
        logged = [NS(kind="working", weight=kg, reps=5, duration_seconds=None, distance_m=None) for _, kg in items]
        return NS(
            uuid=uuid.uuid4(),
            performed_at=datetime(2026, 11, 1, tzinfo=UTC),
            items=[
                NS(exercise_id=ids[name], exercise_name=name, weight_unit="kg", sets=[s])
                for (name, _), s in zip(items, logged, strict=True)
            ],
        )

    lifts, heaviest = _lifts([w(("Raise", 8), ("Squat", 100)), w(("Raise", 14), ("Squat", 110))])
    # The raise went up 75%, the squat 10%: but 10 kg beats 6.
    assert [lift.exercise_name for lift in lifts] == ["Squat", "Raise"]
    assert (heaviest.exercise_name, heaviest.weight) == ("Squat", 110)


def test_week_streak():
    mondays = [date(2026, 11, 2), date(2026, 11, 9), date(2026, 11, 16), date(2026, 11, 30), date(2026, 12, 7)]
    assert week_streak(set(mondays)) == 3
    assert week_streak({date(2025, 12, 29), date(2026, 1, 5)}) == 2  # across New Year
    assert week_streak(set()) == 0


async def test_week_recap(client, user):
    h = user["headers"]
    await client.put(f"/api/v1/exercises/{uuid.uuid4()}", json={"name": "Bench Press", "muscle_group": "chest"}, headers=h)
    await put_workout(client, h, "2026-11-10T09:00:00Z", [bench((100, 5), (100, 5))])  # the week before
    # Monday 01:00 in Taipei is still Sunday in UTC: it belongs to the week asked for, in Taipei.
    await put_workout(client, h, "2026-11-15T17:00:00Z", [bench((102.5, 5), (100, 5), (60, 10))], duration=3000)
    await put_workout(
        client,
        h,
        "2026-11-19T09:00:00Z",
        [
            bench((225, 3), unit="lb"),
            {"exercise_name": "Running", "sets": [{"weight": 0, "reps": 0, "distance_m": 5000, "duration_seconds": 1500}]},
            {"exercise_name": "Bench Press", "sets": [{"weight": 140, "reps": 1, "kind": "warmup"}]},
        ],
    )
    await put_workout(client, h, "2026-11-23T09:00:00Z", [bench((50, 5))])  # the week after

    r = await client.get(URL, params={"period": "week", "day": "2026-11-18", "tz": "Asia/Taipei"}, headers=h)
    assert r.status_code == 200, r.text
    recap = r.json()
    assert (recap["start"], recap["end"]) == ("2026-11-16", "2026-11-23")
    assert recap["days"] == ["2026-11-16", "2026-11-19"]
    t = recap["totals"]
    assert (t["workouts"], t["duration_seconds"], t["working_sets"]) == (2, 6600, 5)  # the warm-up doesn't count
    assert t["volume_kg"] == pytest.approx(102.5 * 5 + 100 * 5 + 60 * 10 + 225 * 0.45359237 * 3, abs=0.1)
    assert (t["distance_m"], t["cardio_seconds"]) == (5000, 1500)
    assert (recap["previous"]["workouts"], recap["previous"]["working_sets"]) == (1, 2)

    # 102.5 × 5 beats last week's 100 × 5. 225 lb × 3 (102.1 kg, est. 1RM 112.3) beats neither 102.5 kg
    # nor its est. 1RM of 119.6, and the first run only sets the bar.
    kinds = [(r["exercise_name"], r["weight"], r["kinds"]) for r in recap["records"]]
    assert kinds == [("Bench Press", 102.5, ["weight", "e1rm"])]
    assert recap["exercises"][0] | {"exercise_id": None} == {
        "exercise_id": None,
        "exercise_name": "Bench Press",
        "sets": 4,
        "volume_kg": pytest.approx(t["volume_kg"], abs=0.1),
    }
    assert recap["muscles"]["chest"] == 4
    assert recap["xp"] == 0  # nothing banked until GET /progress has run
    await client.get("/api/v1/progress", params={"tz": "Asia/Taipei"}, headers=h)
    recap = (await client.get(URL, params={"period": "week", "day": "2026-11-18", "tz": "Asia/Taipei"}, headers=h)).json()
    assert recap["xp"] > 0
    assert recap["unlocks"] == [] or all(u["title"] for u in recap["unlocks"])


async def test_month_recap_and_an_empty_one(client, user):
    h = user["headers"]
    await put_workout(client, h, "2026-10-31T09:00:00Z", [bench((80, 5))])
    await put_workout(client, h, "2026-11-01T09:00:00Z", [bench((85, 5))])
    recap = (await client.get(URL, params={"period": "month", "day": "2026-11-30"}, headers=h)).json()
    assert (recap["start"], recap["end"], recap["totals"]["workouts"], recap["previous"]["workouts"]) == (
        "2026-11-01",
        "2026-12-01",
        1,
        1,
    )
    empty = (await client.get(URL, params={"period": "month", "day": "2025-01-10"}, headers=h)).json()
    assert empty["totals"]["workouts"] == 0 and empty["records"] == [] and empty["days"] == []


async def test_recap_is_yours_only_and_checks_the_time_zone(client, user, make_user):
    await put_workout(client, user["headers"], "2026-11-19T09:00:00Z", [bench((100, 5))])
    other = await make_user(email="kyle@example.com")
    r = await client.get(URL, params={"period": "week", "day": "2026-11-19"}, headers=other["headers"])
    assert r.json()["totals"]["workouts"] == 0
    r = await client.get(URL, params={"period": "week", "day": "2026-11-19", "tz": "Mars/Olympus"}, headers=other["headers"])
    assert r.status_code == 422
    assert (await client.get(URL, params={"period": "decade", "day": "2026-11-19"}, headers=other["headers"])).status_code == 422


async def test_year_recap(client, user, make_user):
    h = user["headers"]
    await client.put(f"/api/v1/exercises/{uuid.uuid4()}", json={"name": "Bench Press", "muscle_group": "chest"}, headers=h)
    await put_workout(client, h, "2025-12-31T09:00:00Z", [bench((70, 5))])  # last year
    # 1 Jan 01:00 in Taipei: still 2025 in UTC, but the year's first workout in Taipei.
    first = await put_workout(client, h, "2025-12-31T17:00:00Z", [bench((80, 5), (80, 5))], duration=2400)
    # Monday 11:00 in Taipei.
    await put_workout(client, h, "2026-03-02T03:00:00Z", [bench((85, 5))], duration=5400)
    await put_workout(
        client,
        h,
        "2026-03-09T03:00:00Z",  # the next Monday
        [
            bench((200, 5), unit="lb"),  # 90.7 kg × 5: est. 1RM 105.8 kg (233.3 lb)
            {"exercise_name": "Deadlift", "sets": [{"weight": 140, "reps": 3}, {"weight": 150, "reps": 1, "kind": "warmup"}]},
        ],
        duration=None,
    )
    longest = await put_workout(client, h, "2026-06-12T12:00:00Z", [bench((60, 15))], duration=7200)  # 20:00, a Friday
    await put_workout(client, h, "2027-01-02T09:00:00Z", [bench((100, 5))])  # next year

    for at, weight, unit in (("2026-02-01T08:00:00Z", 180, "lb"), ("2026-11-01T08:00:00Z", 80, "kg")):
        r = await client.put(
            f"/api/v1/body-weights/{uuid.uuid4()}", json={"measured_at": at, "weight": weight, "unit": unit}, headers=h
        )
        assert r.status_code in (200, 201), r.text

    kyle = await make_user(email="kyle@example.com", name="Kyle Reese")
    assert (await client.put(f"/api/v1/community/feed/{longest}/high-five", headers=kyle["headers"])).status_code == 204
    await client.get("/api/v1/progress", params={"tz": "Asia/Taipei"}, headers=h)  # banks the XP

    r = await client.get(URL, params={"period": "year", "day": "2026-07-01", "tz": "Asia/Taipei"}, headers=h)
    assert r.status_code == 200, r.text
    recap = r.json()
    assert (recap["start"], recap["end"], recap["totals"]["workouts"], recap["previous"]["workouts"]) == (
        "2026-01-01",
        "2027-01-01",
        4,
        1,
    )
    y = recap["year"]
    assert (y["first_workout"]["workout_id"], y["first_ever"]) == (first, False)
    assert (y["longest_workout"]["workout_id"], y["longest_workout"]["duration_seconds"]) == (longest, 7200)
    assert y["months"] == [1, 0, 2, 0, 0, 1, 0, 0, 0, 0, 0, 0]
    assert y["weekdays"] == [2, 0, 0, 1, 1, 0, 0]  # Mondays; Thursday 1 Jan; a Friday
    assert (y["hours"][1], y["hours"][11], y["hours"][20], sum(y["hours"])) == (1, 2, 1, 4)
    # Weeks of 29 Dec, 2 Mar, 9 Mar and 8 Jun: the two in March are in a row.
    assert (y["active_weeks"], y["week_streak"]) == (4, 2)
    # Bench: est. 1RM 93.3 kg in the first workout, 105.8 kg at best (the 200 lb set, so in lb).
    # 60 × 15 has too many reps to count; the deadlift was done once.
    assert [(lift["exercise_name"], lift["weight_unit"], lift["weight"], lift["reps"]) for lift in y["lifts"]] == [
        ("Bench Press", "lb", 200, 5)
    ]
    assert y["lifts"][0]["first_e1rm"] == pytest.approx(80 * (1 + 5 / 30) / 0.45359237, abs=0.1)
    assert y["lifts"][0]["best_e1rm"] == pytest.approx(200 * (1 + 5 / 30), abs=0.1)
    assert (y["heaviest"]["exercise_name"], y["heaviest"]["weight"], y["heaviest"]["reps"]) == ("Deadlift", 140, 3)
    assert y["level_start"] < y["level_end"] or y["xp"] == 0
    assert y["xp"] >= recap["xp"] > 0
    assert (y["high_fives"], y["high_fives_given"], y["goals_reached"]) == (1, 0, 0)
    bw = y["body_weight"]
    assert (bw["first"], bw["last"], bw["unit"]) == (pytest.approx(81.6, abs=0.05), 80, "kg")

    kyles = (await client.get(URL, params={"period": "year", "day": "2026-07-01"}, headers=kyle["headers"])).json()
    assert kyles["totals"]["workouts"] == 0
    y = kyles["year"]
    assert (y["first_workout"], y["first_ever"], y["longest_workout"], y["lifts"], y["heaviest"]) == (
        None,
        False,
        None,
        [],
        None,
    )
    assert (y["high_fives_given"], y["level_start"], y["level_end"], y["body_weight"]) == (1, 1, 1, None)
    week = (await client.get(URL, params={"period": "week", "day": "2026-03-02"}, headers=h)).json()
    assert week["year"] is None


async def test_first_year(client, user):
    """Someone who started this year: their first workout was their first ever."""
    h = user["headers"]
    await put_workout(client, h, "2026-11-16T10:00:00Z", [bench((60, 8))])
    y = (await client.get(URL, params={"period": "year", "day": "2026-12-31"}, headers=h)).json()["year"]
    assert y["first_ever"] is True and y["lifts"] == [] and y["week_streak"] == 1
