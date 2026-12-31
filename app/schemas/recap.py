from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from app.schemas.common import PrKind, WeightUnit

Period = Literal["week", "month", "year"]


class RecapTotals(BaseModel):
    workouts: int = 0
    duration_seconds: int = 0  # of the workouts that have one
    working_sets: int = 0
    reps: int = 0
    volume_kg: float = 0.0  # weight × reps of working sets
    distance_m: float = 0.0  # cardio
    cardio_seconds: int = 0  # timed and cardio sets


class RecapRecord(BaseModel):
    """A set that broke a record, and which ones."""

    exercise_id: UUID
    exercise_name: str
    kinds: list[PrKind]
    weight: float
    reps: int
    weight_unit: WeightUnit
    duration_seconds: int | None
    distance_m: float | None
    performed_at: datetime
    workout_id: UUID


class RecapExercise(BaseModel):
    exercise_id: UUID
    exercise_name: str
    sets: int  # working sets
    volume_kg: float


class RecapUnlock(BaseModel):
    achievement: str
    icon: str
    title: str
    medal: str
    unlocked_at: datetime


class RecapWorkout(BaseModel):
    workout_id: UUID
    name: str | None
    performed_at: datetime
    duration_seconds: int | None


class RecapLift(BaseModel):
    """An exercise's estimated 1RM (Epley, sets of 1-12 reps) at its first workout
    of the period and at its best, in the unit of its best set."""

    exercise_id: UUID
    exercise_name: str
    weight_unit: WeightUnit
    first_e1rm: float
    best_e1rm: float
    weight: float  # the best set
    reps: int


class RecapSet(BaseModel):
    exercise_id: UUID
    exercise_name: str
    weight: float
    reps: int
    weight_unit: WeightUnit
    performed_at: datetime
    workout_id: UUID


class RecapBodyWeight(BaseModel):
    """The first and last weigh-ins of the period, both in the last one's unit."""

    first: float
    last: float
    unit: WeightUnit
    first_at: datetime
    last_at: datetime


class RecapYear(BaseModel):
    """What only a year's recap tells: the year in review."""

    first_workout: RecapWorkout | None
    first_ever: bool  # nothing was logged before the year's first workout
    longest_workout: RecapWorkout | None
    months: list[int]  # workouts per month, January first
    weekdays: list[int]  # workouts per weekday, Monday first
    hours: list[int]  # workouts by the hour they started, 0 to 23
    active_weeks: int  # weeks (Monday to Sunday) with a workout
    week_streak: int  # the most such weeks in a row
    lifts: list[RecapLift]  # the biggest gains in estimated 1RM (compared in kg) first, up to 5
    heaviest: RecapSet | None  # the heaviest working set (compared in kg)
    xp: int  # banked in the year: its workouts' and the titles reached
    level_start: int  # the level the year began at
    level_end: int  # and ended at (so far)
    high_fives: int  # received on the year's workouts
    high_fives_given: int
    goals_reached: int
    body_weight: RecapBodyWeight | None  # with two weigh-ins or more


class RecapOut(BaseModel):
    """A week (Monday to Sunday), calendar month or calendar year of training, in the asked time zone."""

    period: Period
    start: date
    end: date  # the day after the last one
    totals: RecapTotals
    previous: RecapTotals  # the period before, to compare with
    days: list[date]  # days with a workout
    records: list[RecapRecord]
    exercises: list[RecapExercise]  # most working sets first
    muscles: dict[str, int]  # working sets per muscle group
    xp: int  # banked by the period's workouts
    unlocks: list[RecapUnlock]  # tiers reached in the period, oldest first
    year: RecapYear | None = None  # a year's only
