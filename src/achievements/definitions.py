"""Achievement definitions.

Importing this module registers every AchievementDef into the global registry.
It is imported from AchievementsConfig.ready() so registration happens at startup.

Each threshold is a callable taking the user and returning a bool. Thresholds are
evaluated on every request by the middleware, so keep them cheap (a single
.exists()/.count() query each).
"""

from __future__ import annotations

from .achievements import AchievementDef


def _workout_count(user) -> int:
    from workouts.models import Workout

    return Workout.objects.filter(user=user, confirmed_at__isnull=False).count()


def _achievement_count(user) -> int:
    from achievements.models import Achievement

    return Achievement.objects.filter(user=user).count()


def _has_cardio(user) -> bool:
    from workouts.models import CardioExercise

    return CardioExercise.objects.filter(
        workout__user=user, workout__confirmed_at__isnull=False
    ).exists()


def _has_strength(user) -> bool:
    from workouts.models import StrengthExercise

    return StrengthExercise.objects.filter(
        workout__user=user, workout__confirmed_at__isnull=False
    ).exists()


def _has_earned_n_gems(user, n) -> bool:
    """Tracks lifetime gems, not current spendable balance.
    Once earned, the achievement stays earned even if the user later spends all their gems."""
    from gems.middleware import lifetime_gems

    return lifetime_gems(user) >= n


def _exercise_count(user, model_name) -> int:
    from workouts import models

    return (
        getattr(models, model_name)
        .objects.filter(workout__user=user, workout__confirmed_at__isnull=False)
        .count()
    )


def _confirmed_strength(user):
    from workouts.models import StrengthExercise

    return StrengthExercise.objects.filter(
        workout__user=user, workout__confirmed_at__isnull=False
    )


def _lifetime_strength_sets(user) -> int:
    from django.db.models import Sum

    return _confirmed_strength(user).aggregate(t=Sum("sets"))["t"] or 0


def _lifetime_strength_reps(user) -> int:
    from django.db.models import F, Sum

    return _confirmed_strength(user).aggregate(t=Sum(F("sets") * F("reps")))["t"] or 0


def _has_centurion_exercise(user) -> bool:
    """100+ reps (sets × reps) of one movement within one workout.

    Split entries of the same movement in a workout add up; different
    workouts or different movements don't.
    """
    from django.db.models import F, Sum

    return (
        _confirmed_strength(user)
        .values("workout", "movement")
        .annotate(total_reps=Sum(F("sets") * F("reps")))
        .filter(total_reps__gte=100)
        .exists()
    )


def _distinct_strength_movements(user) -> int:
    return _confirmed_strength(user).values("movement").distinct().count()


def _gem_credits(user, *, rule_keys=None, category=None) -> int:
    """Lifetime gems credited by the given rules or category (positive only)."""
    from django.db.models import Sum
    from gems.models import GemTransaction

    qs = GemTransaction.objects.filter(user=user, amount__gt=0)
    if rule_keys is not None:
        qs = qs.filter(rule_key__in=rule_keys)
    if category is not None:
        qs = qs.filter(category=category)
    return qs.aggregate(t=Sum("amount"))["t"] or 0


def check_cache(user) -> dict:
    """Per-check scratch space set up by check_achievements (empty otherwise).

    Outside a check run there's nothing to share, so this returns a fresh dict
    and callers just recompute.
    """
    return getattr(user, "_achievement_check_cache", {})


def _heaviest_lift_lb(user) -> float:
    """The heaviest weight (in lb) the user has logged on any strength row.

    Weights are pint strings the database can't compare, so this is a Python
    scan; it's cached for the duration of one achievement check so the seven
    heaviest-lift milestones share a single scan.
    """
    cache = check_cache(user)
    if "heaviest_lift_lb" not in cache:
        from gems.definitions import lifted_lb

        heaviest = 0.0
        for ex in (
            _confirmed_strength(user)
            .exclude(weight__isnull=True)
            .select_related("movement")
        ):
            lb = lifted_lb(ex)
            if lb is not None and lb > heaviest:
                heaviest = lb
        cache["heaviest_lift_lb"] = heaviest
    return cache["heaviest_lift_lb"]


# def _has_hoarded_n_gems(user, n) -> bool:
#     """Tracks current gem balance. Rewards saving up."""
#     from gems.middleware import gem_balance

#     return gem_balance(user) >= n


AchievementDef(
    key="one_workout",
    name="Getting Started",
    description="You logged your first workout.",
    threshold=lambda user: _workout_count(user) >= 1,
)

AchievementDef(
    key="three_workouts",
    name="Warming Up",
    description="You've logged three workouts.",
    threshold=lambda user: _workout_count(user) >= 3,
)

AchievementDef(
    key="six_workouts",
    name="Hooked",
    description="You've logged six workouts.",
    threshold=lambda user: _workout_count(user) >= 6,
)

AchievementDef(
    key="ten_workouts",
    name="Commitment",
    description="You've logged ten workouts.",
    threshold=lambda user: _workout_count(user) >= 10,
)

AchievementDef(
    key="fifteen_workouts",
    name="Greasing That Groove",
    description="You've logged 15 workouts.",
    threshold=lambda user: _workout_count(user) >= 15,
)

AchievementDef(
    key="twenty_workouts",
    name="Dedication",
    description="You've logged 20 workouts.",
    threshold=lambda user: _workout_count(user) >= 20,
)

AchievementDef(
    key="twenty_five_workouts",
    name="Quarter-Hundo",
    description="You've logged 25 workouts!",
    threshold=lambda user: _workout_count(user) >= 25,
)

AchievementDef(
    key="fifty_workouts",
    name="Committed",
    description="You've logged 50 workouts!",
    threshold=lambda user: _workout_count(user) >= 50,
)

AchievementDef(
    key="first_cardio",
    name="On the Move",
    description="You recorded your first cardio exercise.",
    threshold=_has_cardio,
)

AchievementDef(
    key="first_strength",
    name="Lifting Off",
    description="You recorded your first strength exercise.",
    threshold=_has_strength,
)

AchievementDef(
    key="metachievement",
    name="Metachievement",
    description="You earned an achievement. That's worth an achievement.",
    threshold=lambda user: _achievement_count(user) >= 1,
)

AchievementDef(
    key="pentachievement",
    name="Pentachievement",
    description="You've earned five achievements.",
    threshold=lambda user: _achievement_count(user) >= 5,
)

AchievementDef(
    key="megachievement",
    name="Megachievement",
    description="You've earned ten achievements.",
    threshold=lambda user: _achievement_count(user) >= 10,
)

AchievementDef(
    key="ultrachievement",
    name="Ultrachievement",
    description="You've earned 25 achievements!",
    threshold=lambda user: _achievement_count(user) >= 25,
)

AchievementDef(
    key="first_gem",
    name="Stats, Gems, and Webs",
    description="You gained your first gem.",
    threshold=lambda user: _has_earned_n_gems(user, 1),
)

AchievementDef(
    key="five_gems",
    name="Breaking Ground",
    description="You've gained five gems.",
    threshold=lambda user: _has_earned_n_gems(user, 5),
)

AchievementDef(
    key="ten_gems",
    name="Pay Dirt",
    description="You've gained ten gems. Don't stop now!",
    threshold=lambda user: _has_earned_n_gems(user, 10),
)

AchievementDef(
    key="twenty_gems",
    name="Capital Gains",
    description="You've gained 20 gems. Check out those GAINS.",
    threshold=lambda user: _has_earned_n_gems(user, 20),
)

AchievementDef(
    key="fifty_gems",
    name="Jackpot",
    description="You've gained 50 gems!",
    threshold=lambda user: _has_earned_n_gems(user, 50),
)

AchievementDef(
    key="seventy_five_gems",
    name="Mother Lode",
    description="You've gained 75 gems. Swim in them, if you haven't spent them...",
    threshold=lambda user: _has_earned_n_gems(user, 75),
)

AchievementDef(
    key="one_hundred_gems",
    name="Dwarfmaxxing",
    description="You've gained 100 gems!",
    threshold=lambda user: _has_earned_n_gems(user, 100),
)

# ---------------------------------------------------------------------------
# Strength
# ---------------------------------------------------------------------------

AchievementDef(
    key="ten_strength",
    name="Onward and Upward",
    description="You've logged ten strength exercises.",
    threshold=lambda user: _exercise_count(user, "StrengthExercise") >= 10,
)

AchievementDef(
    key="fifty_strength",
    name="Rack Regular",
    description="You've logged 50 strength exercises.",
    threshold=lambda user: _exercise_count(user, "StrengthExercise") >= 50,
)

AchievementDef(
    key="hundred_sets",
    name="Set Collector",
    description="You've done 100 sets of strength movements.",
    threshold=lambda user: _lifetime_strength_sets(user) >= 100,
)

AchievementDef(
    key="five_hundred_reps",
    name="Practice Makes Perfect",
    description="You've done 500 reps of strength movements.",
    threshold=lambda user: _lifetime_strength_reps(user) >= 500,
)

AchievementDef(
    key="thousand_reps",
    name="Rep Machine",
    description="You've done 1,000 reps of strength work!",
    threshold=lambda user: _lifetime_strength_reps(user) >= 1000,
)

AchievementDef(
    key="ten_thousand_reps",
    name="Ten Thousand Hours",
    description="You've done 10,000 reps of strength work!",
    threshold=lambda user: _lifetime_strength_reps(user) >= 10000,
)

AchievementDef(
    key="centurion",
    name="Centurion",
    description="You did 100+ reps of one movement in a single workout.",
    threshold=_has_centurion_exercise,
)

AchievementDef(
    key="five_movements",
    name="Well-Rounded",
    description="You've trained 5 different strength movements.",
    threshold=lambda user: _distinct_strength_movements(user) >= 5,
)

# Poundage milestones read the strength_volume gem credits (1 per 5,000 lb).
AchievementDef(
    key="five_k_lb",
    name="Five Thousand Plateaus",
    description="You've moved 5,000 lb in total. That makes you 5,000x more powerful than Deleuze and Guattari combined.",
    threshold=lambda user: _gem_credits(user, rule_keys=["strength_volume"]) >= 1,
)

AchievementDef(
    key="ten_k_lb",
    name="Ten Thousand Mountains",
    description="You've moved 10,000 lb in total. You're as mighty as the Himalayas.",
    threshold=lambda user: _gem_credits(user, rule_keys=["strength_volume"]) >= 2,
)

AchievementDef(
    key="hundred_k_lb",
    name="Six Figures",
    description="You've moved 100,000 lb in total. I assume you're jacked!",
    threshold=lambda user: _gem_credits(user, rule_keys=["strength_volume"]) >= 20,
)

_PR_RULES = ["strength_volume_pr", "strength_weight_pr"]

AchievementDef(
    key="first_pr",
    name="New Personal Best",
    description="You set your first personal record.",
    threshold=lambda user: _gem_credits(user, rule_keys=_PR_RULES) >= 1,
)

AchievementDef(
    key="ten_prs",
    name="Record Breaker",
    description="You've set 10 personal records.",
    threshold=lambda user: _gem_credits(user, rule_keys=_PR_RULES) >= 10,
)

AchievementDef(
    key="fifty_strength_gems",
    name="Gemcarving",
    description="You've earned 50 gems from strength work.",
    threshold=lambda user: _gem_credits(user, category="strength") >= 50,
)

# Heaviest-lift milestones: earned the first time any movement is logged at or
# above the weight. The 25 lb and 50 lb names are placeholders pending a final
# pick (see issue #16).
for _key, _name, _lb in [
    ("lift_25_lb", "Picking Things Up", 25),
    ("lift_50_lb", "Heavy Lifting", 50),
    ("lift_100_lb", "Triple Digits", 100),
    ("one_plate", "One Plate", 135),
    ("two_plates", "Two Plates", 225),
    ("three_plates", "Three Plates", 315),
    ("four_plates", "Four Plates", 405),
]:
    AchievementDef(
        key=_key,
        name=_name,
        description=f"You lifted {_lb} lb.",
        threshold=lambda user, lb=_lb: _heaviest_lift_lb(user) >= lb,
    )

# ---------------------------------------------------------------------------
# Cardio
# ---------------------------------------------------------------------------

AchievementDef(
    key="ten_cardio",
    name="Breathing Deep",
    description="You've logged 10 cardio exercises.",
    threshold=lambda user: _exercise_count(user, "CardioExercise") >= 10,
)

AchievementDef(
    key="fifty_cardio",
    name="Oxygenmaxxing",
    description="You've logged 50 cardio exercises.",
    threshold=lambda user: _exercise_count(user, "CardioExercise") >= 50,
)

# Mileage and time read the cardio gem credits: cardio_distance is 1 per mile,
# cardio_duration is 1 per 10 minutes.
for _key, _name, _desc, _miles in [
    ("ten_miles", "Double Digits", "You've done ten miles of cardio.", 10),
    ("half_marathon_miles", "Half Marathon", "You've done 13 miles of cardio.", 13),
    (
        "marathon_miles",
        "Marathon",
        "You've covered 26 miles of cardio. You're ready to remake a classic 90s game.",
        26,
    ),
    ("fifty_miles", "Half Century", "You've done 50 miles of cardio.", 50),
    ("hundred_miles", "Century", "You've done 100 miles of cardio!", 100),
]:
    AchievementDef(
        key=_key,
        name=_name,
        description=_desc,
        threshold=lambda user, n=_miles: (
            _gem_credits(user, rule_keys=["cardio_distance"]) >= n
        ),
    )

for _key, _name, _desc, _tens in [
    ("one_hour_cardio", "Power Hour", "You've done an hour of cardio.", 6),
    ("five_hours_cardio", "Long Haul", "You've done 5 hours of cardio.", 30),
    ("day_of_cardio", "Around the Clock", "You've done 24 hours of cardio!", 144),
]:
    AchievementDef(
        key=_key,
        name=_name,
        description=_desc,
        threshold=lambda user, n=_tens: (
            _gem_credits(user, rule_keys=["cardio_duration"]) >= n
        ),
    )

# AchievementDef(
#     key="hoard_twenty_five_gems",
#     name="Thrifty",
#     description="You've socked away twenty-five gems.",
#     threshold=lambda user: _has_hoarded_n_gems(user, 25),
# )

# AchievementDef(
#     key="hoard_fifty_gems",
#     name="Goblin Mode",
#     description="You've stockpiled fifty gems.",
#     threshold=lambda user: _has_hoarded_n_gems(user, 50),
# )

# AchievementDef(
#     key="hoard_one_hundred_gems",
#     name="Dragon Hoard",
#     description="You've hoarded one hundred gems!",
#     threshold=lambda user: _has_hoarded_n_gems(user, 100),
# )
