"""Gem rule definitions.

Importing this module registers every GemRuleDef into the global registry. It is
imported from GemsConfig.ready() so registration happens at startup.

Each rule's `entitled(user)` returns the cumulative number of gems the user
should have earned from that rule. Unlike achievement thresholds these are not a
single cheap query: the cardio rules and the weight-based strength rules load
the user's exercises and sum pint quantities in Python, because
distances/durations/weights are stored as strings (PintField is a CharField) and the database can't SUM them. That's fine
at per-user scale but heavier than an .exists(), so keep the rule set small.
"""

from __future__ import annotations

import math
from zoneinfo import ZoneInfo

from .gems import GemRuleDef


def _total_cardio_miles(user) -> float:
    from workouts.models import CardioExercise

    total_mi = 0.0
    for ex in CardioExercise.objects.filter(
        workout__user=user, workout__confirmed_at__isnull=False
    ):
        if ex.distance is None:
            continue
        try:
            total_mi += float(ex.distance.to("mile").magnitude)
        except Exception:
            # Distance recorded in a non-length unit; it can't count toward
            # mileage, so skip it rather than blow up the whole grant.
            continue
    return total_mi


def _total_cardio_minutes(user) -> float:
    from workouts.models import CardioExercise

    total_min = 0.0
    for ex in CardioExercise.objects.filter(
        workout__user=user, workout__confirmed_at__isnull=False
    ):
        if ex.duration is None:
            continue
        try:
            total_min += float(ex.duration.to("minute").magnitude)
        except Exception:
            continue
    return total_min


def _strength_rows(user):
    """Confirmed strength exercises in chronological order (date, then id)."""
    from workouts.models import StrengthExercise

    return (
        StrengthExercise.objects.filter(
            workout__user=user, workout__confirmed_at__isnull=False
        )
        .select_related("movement")
        .order_by("workout__date", "workout__id", "id")
    )


def weight_in_lb(ex) -> float | None:
    """The exercise's weight in pounds, or None for bodyweight/non-mass rows."""
    if ex.weight is None:
        return None
    try:
        return float(ex.weight.to("pound").magnitude)
    except Exception:
        # Weight recorded in a non-mass unit; it can't count toward poundage
        # or records, so skip it rather than blow up the whole grant.
        return None


def lifted_lb(ex) -> float | None:
    """Like weight_in_lb, but None when the weight isn't a lifted load.

    Poundage, volume PRs and heaviest-lift milestones use this, so a resistance
    setting (e.g. a grip trainer's spring rating) never counts as mass moved.
    """
    if not ex.movement.weight_is_load:
        return None
    return weight_in_lb(ex)


def _total_strength(user, field_expr) -> int:
    from django.db.models import Sum

    from workouts.models import StrengthExercise

    total = StrengthExercise.objects.filter(
        workout__user=user, workout__confirmed_at__isnull=False
    ).aggregate(total=Sum(field_expr))["total"]
    return total or 0


def _total_sets(user) -> int:
    return _total_strength(user, "sets")


def _total_reps(user) -> int:
    from django.db.models import F

    return _total_strength(user, F("sets") * F("reps"))


def _total_poundage(user) -> float:
    total = 0.0
    for ex in _strength_rows(user):
        lb = lifted_lb(ex)
        if lb is not None:
            total += ex.sets * ex.reps * lb
    return total


def _count_records(user, value) -> int:
    """Count personal-record events across the user's strength history.

    `value(ex)` gives a row's score (or None to skip it). Workouts are walked in
    order keeping a running best per movement; a workout earns one record per
    movement when its best score for that movement strictly beats every earlier
    workout's. A movement's first appearance only sets the starting best, and
    ties don't count.
    """
    best: dict[int, float] = {}
    records = 0
    current_workout = None
    workout_best: dict[int, float] = {}

    def close_workout():
        nonlocal records
        for movement_id, v in workout_best.items():
            prev = best.get(movement_id)
            if prev is not None and v > prev:
                records += 1
            if prev is None or v > prev:
                best[movement_id] = v

    for ex in _strength_rows(user):
        if ex.workout_id != current_workout:
            close_workout()
            current_workout = ex.workout_id
            workout_best = {}
        v = value(ex)
        if v is None:
            continue
        if v > workout_best.get(ex.movement_id, float("-inf")):
            workout_best[ex.movement_id] = v
    close_workout()
    return records


def _row_volume(ex) -> float | None:
    lb = lifted_lb(ex)
    return None if lb is None else ex.sets * ex.reps * lb


def _active_days(user) -> int:
    from workouts.models import Workout

    days = set()
    for w in Workout.objects.filter(user=user, confirmed_at__isnull=False):
        try:
            tz = ZoneInfo(w.timezone or "UTC")
        except Exception:
            tz = ZoneInfo("UTC")
        # `date` is a UTC instant; the gem counts the *local* calendar day the
        # workout was logged in, so two workouts on the same local day are one.
        days.add(w.date.astimezone(tz).date())
    return len(days)


GemRuleDef(
    key="cardio_distance",
    name="+1 gem per cumulative mile of cardio",
    category="cardio",
    entitled=lambda user: int(math.floor(_total_cardio_miles(user))),
)

GemRuleDef(
    key="cardio_duration",
    name="+1 gem per cumulative 10 minutes of cardio",
    category="cardio",
    entitled=lambda user: int(_total_cardio_minutes(user) // 10),
)

GemRuleDef(
    key="active_days",
    name="+1 gem per day where you worked out at least once",
    category="consistency",
    # 1 gem per distinct local calendar day with a workout.
    entitled=_active_days,
)

GemRuleDef(
    key="strength_sets",
    name="+1 gem per 10 cumulative sets of strength work",
    category="strength",
    entitled=lambda user: _total_sets(user) // 10,
)

GemRuleDef(
    key="strength_reps",
    name="+1 gem per 100 cumulative reps of strength work",
    category="strength",
    entitled=lambda user: _total_reps(user) // 100,
)

GemRuleDef(
    key="strength_volume",
    name="+1 gem per 5,000 lb of cumulative poundage (sets × reps × weight)",
    category="strength",
    entitled=lambda user: int(_total_poundage(user) // 5000),
)

GemRuleDef(
    key="strength_volume_pr",
    name="+1 gem per new best sets × reps × weight on a movement",
    category="strength",
    entitled=lambda user: _count_records(user, _row_volume),
)

GemRuleDef(
    key="strength_weight_pr",
    name="+1 gem per new heaviest weight on a movement",
    category="strength",
    entitled=lambda user: _count_records(user, weight_in_lb),
)
