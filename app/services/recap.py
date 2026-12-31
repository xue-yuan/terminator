"""A week's, month's or year's training in review (GET /recap): totals against
the period before, the records broken, the exercises and muscles worked, the
XP banked and the titles reached. A year's also has its highlights (RecapYear):
the first and longest workouts, habits, strength gains, levels and so on."""

from collections import defaultdict
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.body_weight import BodyWeight
from app.models.goal import Goal
from app.models.high_five import HighFive
from app.models.progress import AchievementUnlock, XpAward
from app.models.workout import Workout, WorkoutItem
from app.schemas.recap import (
    Period,
    RecapBodyWeight,
    RecapExercise,
    RecapLift,
    RecapOut,
    RecapRecord,
    RecapSet,
    RecapTotals,
    RecapUnlock,
    RecapWorkout,
    RecapYear,
)
from app.services.achievements import ACHIEVEMENTS, BY_ID, level_for
from app.services.exercise import KG_PER_LB
from app.services.progress import ProgressService
from app.services.records import mark_prs


def period_bounds(period: Period, day: date) -> tuple[date, date, date]:
    """(start, end, previous start) of the period `day` falls in; end is exclusive."""
    if period == "year":
        return date(day.year, 1, 1), date(day.year + 1, 1, 1), date(day.year - 1, 1, 1)
    if period == "week":
        start = day - timedelta(days=day.weekday())
        return start, start + timedelta(weeks=1), start - timedelta(weeks=1)
    start = day.replace(day=1)
    end = (start + timedelta(days=32)).replace(day=1)
    previous = (start - timedelta(days=1)).replace(day=1)
    return start, end, previous


def _is_logged(s) -> bool:
    """A working set that counts: reps, or a time or a distance (timed and cardio sets)."""
    return s.kind == "working" and (s.reps > 0 or (s.duration_seconds or 0) > 0 or (s.distance_m or 0) > 0)


def _totals(workouts: list[Workout]) -> RecapTotals:
    t = RecapTotals(workouts=len(workouts))
    for w in workouts:
        t.duration_seconds += w.duration_seconds or 0
        for item in w.items:
            to_kg = KG_PER_LB if item.weight_unit == "lb" else 1.0
            for s in item.sets:
                if not _is_logged(s):
                    continue
                t.working_sets += 1
                t.reps += s.reps
                t.volume_kg += s.weight * to_kg * s.reps
                t.distance_m += s.distance_m or 0
                t.cardio_seconds += s.duration_seconds or 0
    t.volume_kg = round(t.volume_kg, 1)
    return t


def _e1rm(kg: float, reps: int) -> float | None:
    """Epley, as the records use it (services/records.py): sets of 1 to 12 reps with a weight."""
    if kg <= 0 or not 1 <= reps <= 12:
        return None
    return kg if reps == 1 else kg * (1 + reps / 30.0)


def _workout(w: Workout) -> RecapWorkout:
    return RecapWorkout(workout_id=w.uuid, name=w.name, performed_at=w.performed_at, duration_seconds=w.duration_seconds)


def week_streak(weeks: set[date]) -> int:
    """The most weeks in a row among these (each a Monday)."""
    best = run = 0
    previous = None
    for week in sorted(weeks):
        run = run + 1 if previous and week - previous == timedelta(weeks=1) else 1
        best = max(best, run)
        previous = week
    return best


def _lifts(workouts: list[Workout], limit: int = 5) -> tuple[list[RecapLift], RecapSet | None]:
    """The biggest gains in estimated 1RM (in kg), from each exercise's first
    workout of the period to its best (exercises done in two workouts or more),
    and the heaviest working set. `workouts` in the order they were done."""
    seen: dict = {}  # exercise id -> {first workout, its best e1RM, the best e1RM and its set, workouts}
    heaviest = None
    for w in workouts:
        for item in w.items:
            to_kg = KG_PER_LB if item.weight_unit == "lb" else 1.0
            for s in item.sets:
                if not _is_logged(s) or s.weight <= 0 or s.reps <= 0:
                    continue
                kg = s.weight * to_kg
                if heaviest is None or (kg, s.reps) > heaviest[0]:
                    heaviest = ((kg, s.reps), item, s, w)
                e1rm = _e1rm(kg, s.reps)
                if e1rm is None:
                    continue
                entry = seen.setdefault(item.exercise_id, {"first": w.uuid, "start": e1rm, "workouts": set()})
                entry["workouts"].add(w.uuid)
                if entry["first"] == w.uuid:
                    entry["start"] = max(entry["start"], e1rm)
                if e1rm > entry.get("best", 0):
                    entry |= {"best": e1rm, "item": item, "set": s}
    lifts = []  # (gain in kg, lift)
    for exercise_id, e in seen.items():
        if len(e["workouts"]) < 2 or e["best"] <= e["start"] * 1.001:
            continue
        item, s = e["item"], e["set"]
        per = KG_PER_LB if item.weight_unit == "lb" else 1.0
        lift = RecapLift(
            exercise_id=exercise_id,
            exercise_name=item.exercise_name,
            weight_unit=item.weight_unit,
            first_e1rm=round(e["start"] / per, 1),
            best_e1rm=round(e["best"] / per, 1),
            weight=s.weight,
            reps=s.reps,
        )
        lifts.append((e["best"] - e["start"], lift))
    # The most kilos gained first: the big lifts lead, not a raise that went from 10 to 15.
    lifts.sort(key=lambda gain: (-gain[0], gain[1].exercise_name.lower()))
    top = None
    if heaviest:
        _, item, s, w = heaviest
        top = RecapSet(
            exercise_id=item.exercise_id,
            exercise_name=item.exercise_name,
            weight=s.weight,
            reps=s.reps,
            weight_unit=item.weight_unit,
            performed_at=w.performed_at,
            workout_id=w.uuid,
        )
    return [lift for _, lift in lifts[:limit]], top


class RecapService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def _workouts(self, user_id: int, start: datetime, end: datetime) -> list[Workout]:
        stmt = (
            select(Workout)
            .where(Workout.user_id == user_id, Workout.performed_at >= start, Workout.performed_at < end)
            .options(selectinload(Workout.items).selectinload(WorkoutItem.sets))
            .order_by(Workout.performed_at, Workout.id)
        )
        return list((await self.db.execute(stmt)).scalars().all())

    async def recap(self, user_id: int, period: Period, day: date, tz: ZoneInfo) -> RecapOut:
        start, end, previous_start = period_bounds(period, day)

        def at(d: date) -> datetime:
            return datetime.combine(d, time.min, tzinfo=tz)

        workouts = await self._workouts(user_id, at(start), at(end))
        before = await self._workouts(user_id, at(previous_start), at(start))
        await mark_prs(self.db, user_id, workouts)
        muscles_of = await ProgressService(self.db).exercise_muscles(user_id)

        records: list[RecapRecord] = []
        exercises: dict = {}
        muscles: dict[str, int] = defaultdict(int)
        for w in workouts:
            for item in w.items:
                to_kg = KG_PER_LB if item.weight_unit == "lb" else 1.0
                for s in item.sets:
                    if not _is_logged(s):
                        continue
                    entry = exercises.setdefault(
                        item.exercise_id,
                        RecapExercise(exercise_id=item.exercise_id, exercise_name=item.exercise_name, sets=0, volume_kg=0),
                    )
                    entry.sets += 1
                    entry.volume_kg += s.weight * to_kg * s.reps
                    muscles[muscles_of.get(item.exercise_id, ("", "other"))[1]] += 1
                    if s.pr:
                        records.append(
                            RecapRecord(
                                exercise_id=item.exercise_id,
                                exercise_name=item.exercise_name,
                                kinds=s.pr,
                                weight=s.weight,
                                reps=s.reps,
                                weight_unit=item.weight_unit,
                                duration_seconds=s.duration_seconds,
                                distance_m=s.distance_m,
                                performed_at=w.performed_at,
                                workout_id=w.uuid,
                            )
                        )
        for entry in exercises.values():
            entry.volume_kg = round(entry.volume_kg, 1)

        xp = 0
        if workouts:
            xp = await self.db.scalar(
                select(func.coalesce(func.sum(XpAward.xp), 0)).where(
                    XpAward.user_id == user_id, XpAward.workout_id.in_([w.uuid for w in workouts])
                )
            )
        unlocks = []
        rows = await self.db.execute(
            select(AchievementUnlock)
            .where(
                AchievementUnlock.user_id == user_id,
                AchievementUnlock.unlocked_at >= at(start),
                AchievementUnlock.unlocked_at < at(end),
            )
            .order_by(AchievementUnlock.unlocked_at)
        )
        for u in rows.scalars():
            achievement = BY_ID.get(u.achievement)
            tier = next((t for t in achievement.tiers if t.target == u.target), None) if achievement else None
            if tier:
                unlocks.append(
                    RecapUnlock(
                        achievement=achievement.id,
                        icon=achievement.icon,
                        title=tier.title,
                        medal=tier.medal,
                        unlocked_at=u.unlocked_at,
                    )
                )

        highlights = None
        if period == "year":
            highlights = await self._year(user_id, workouts, at(start), at(end), tz)

        return RecapOut(
            period=period,
            start=start,
            end=end,
            totals=_totals(workouts),
            previous=_totals(before),
            days=sorted({w.performed_at.astimezone(tz).date() for w in workouts}),
            records=records,
            exercises=sorted(exercises.values(), key=lambda e: (-e.sets, -e.volume_kg, e.exercise_name.lower())),
            muscles=dict(muscles),
            xp=int(xp or 0),
            unlocks=unlocks,
            year=highlights,
        )

    async def _xp_through(self, user_id: int, start: datetime, end: datetime) -> tuple[int, int]:
        """The XP banked before `start`, and before `end`: workouts' by when they
        were done (an award outliving its workout by when it was banked), titles'
        by when they were reached. Levels come from these, as GET /progress has them."""
        done = func.coalesce(Workout.performed_at, XpAward.updated_at)
        workouts = (
            await self.db.execute(
                select(
                    func.coalesce(func.sum(XpAward.xp).filter(done < start), 0),
                    func.coalesce(func.sum(XpAward.xp).filter(done < end), 0),
                )
                .select_from(XpAward)
                .outerjoin(Workout, (Workout.uuid == XpAward.workout_id) & (Workout.user_id == XpAward.user_id))
                .where(XpAward.user_id == user_id)
            )
        ).one()
        tier_xp = {(a.id, t.target): t.xp for a in ACHIEVEMENTS for t in a.tiers}
        before, through = int(workouts[0]), int(workouts[1])
        for achievement, target, unlocked_at in await self.db.execute(
            select(AchievementUnlock.achievement, AchievementUnlock.target, AchievementUnlock.unlocked_at).where(
                AchievementUnlock.user_id == user_id, AchievementUnlock.unlocked_at < end
            )
        ):
            xp = tier_xp.get((achievement, target), 0)
            through += xp
            if unlocked_at < start:
                before += xp
        return before, through

    async def _year(
        self, user_id: int, workouts: list[Workout], start: datetime, end: datetime, tz: ZoneInfo
    ) -> RecapYear:
        local = [w.performed_at.astimezone(tz) for w in workouts]
        months, weekdays, hours = [0] * 12, [0] * 7, [0] * 24
        for t in local:
            months[t.month - 1] += 1
            weekdays[t.weekday()] += 1
            hours[t.hour] += 1
        weeks = {t.date() - timedelta(days=t.weekday()) for t in local}
        timed = [w for w in workouts if w.duration_seconds]
        longest = max(timed, key=lambda w: w.duration_seconds) if timed else None
        lifts, heaviest = _lifts(workouts)

        first_ever = bool(workouts) and not await self.db.scalar(
            select(exists().where(Workout.user_id == user_id, Workout.performed_at < workouts[0].performed_at))
        )
        before, through = await self._xp_through(user_id, start, end)
        in_year = (Workout.performed_at >= start) & (Workout.performed_at < end)
        high_fives = await self.db.scalar(
            select(func.count())
            .select_from(HighFive)
            .join(Workout, Workout.id == HighFive.workout_id)
            .where(Workout.user_id == user_id, in_year)
        )
        given = await self.db.scalar(
            select(func.count()).where(
                HighFive.user_id == user_id, HighFive.created_at >= start, HighFive.created_at < end
            )
        )
        goals = await self.db.scalar(
            select(func.count()).where(Goal.user_id == user_id, Goal.achieved_at >= start, Goal.achieved_at < end)
        )
        weigh_ins = (
            await self.db.execute(
                select(BodyWeight)
                .where(BodyWeight.user_id == user_id, BodyWeight.measured_at >= start, BodyWeight.measured_at < end)
                .order_by(BodyWeight.measured_at)
            )
        ).scalars().all()
        body_weight = None
        if len(weigh_ins) >= 2:
            first, last = weigh_ins[0], weigh_ins[-1]
            factor = 1.0 if first.unit == last.unit else (KG_PER_LB if first.unit == "lb" else 1 / KG_PER_LB)
            body_weight = RecapBodyWeight(
                first=round(first.weight * factor, 1),
                last=last.weight,
                unit=last.unit,
                first_at=first.measured_at,
                last_at=last.measured_at,
            )

        return RecapYear(
            first_workout=_workout(workouts[0]) if workouts else None,
            first_ever=first_ever,
            longest_workout=_workout(longest) if longest else None,
            months=months,
            weekdays=weekdays,
            hours=hours,
            active_weeks=len(weeks),
            week_streak=week_streak(weeks),
            lifts=lifts,
            heaviest=heaviest,
            xp=through - before,
            level_start=level_for(before),
            level_end=level_for(through),
            high_fives=int(high_fives or 0),
            high_fives_given=int(given or 0),
            goals_reached=int(goals or 0),
            body_weight=body_weight,
        )
