import datetime as dt

import pytest

from achievements.achievements import registry
from achievements.middleware import check_achievements
from gems.models import GemTransaction
from workouts.models import CardioExercise, Movement, Workout

EXPECTED_KEYS = {
    "one_workout",
    "ten_workouts",
    "fifty_workouts",
    "first_cardio",
    "first_strength",
    "first_gem",
}


def test_definitions_registered_in_global_registry():
    assert EXPECTED_KEYS <= set(registry)


@pytest.mark.django_db
def test_one_workout_threshold(django_user_model):
    user = django_user_model.objects.create_user(username="thresh", password="pw")
    adef = registry["one_workout"]
    assert adef.threshold(user) is False
    # A draft workout doesn't count.
    workout = Workout.objects.create(
        user=user, date=dt.datetime(2026, 1, 1, 8, 0, tzinfo=dt.timezone.utc)
    )
    assert adef.threshold(user) is False
    # Confirming it makes it count.
    workout.confirmed_at = dt.datetime(2026, 1, 1, 9, 0, tzinfo=dt.timezone.utc)
    workout.save(update_fields=["confirmed_at"])
    assert adef.threshold(user) is True


@pytest.mark.django_db
def test_first_cardio_awarded_via_checker(django_user_model):
    user = django_user_model.objects.create_user(username="cardio", password="pw")
    movement = Movement.objects.create(name="elliptical", kind=Movement.CARDIO)
    workout = Workout.objects.create(
        user=user,
        date=dt.datetime(2026, 1, 1, 8, 0, tzinfo=dt.timezone.utc),
        confirmed_at=dt.datetime(2026, 1, 1, 9, 0, tzinfo=dt.timezone.utc),
    )
    from unsphere.units import u

    CardioExercise.objects.create(
        workout=workout, movement=movement, distance=u("2 miles")
    )

    earned = {a.key for a in check_achievements(user)}
    assert "one_workout" in earned
    assert "first_cardio" in earned
    assert "first_strength" not in earned


@pytest.mark.django_db
def test_first_gem_threshold(django_user_model):
    user = django_user_model.objects.create_user(username="gemmer", password="pw")
    adef = registry["first_gem"]

    # No gems yet.
    assert adef.threshold(user) is False

    # A single credited gem clears the threshold.
    GemTransaction.objects.create(user=user, amount=1, rule_key="cardio_distance")
    assert adef.threshold(user) is True


@pytest.mark.django_db
def test_first_gem_threshold_tracks_lifetime_not_spendable_balance(django_user_model):
    """_has_gems counts gems ever earned, so spending them away keeps it met."""
    user = django_user_model.objects.create_user(username="spender", password="pw")
    adef = registry["first_gem"]

    GemTransaction.objects.create(user=user, amount=3, rule_key="active_days")
    assert adef.threshold(user) is True

    # Spend the whole balance: lifetime earnings are unchanged, so it stays met.
    GemTransaction.objects.create(user=user, amount=-3)
    assert adef.threshold(user) is True


@pytest.mark.django_db
def test_first_gem_awarded_via_checker(django_user_model):
    user = django_user_model.objects.create_user(username="gemcheck", password="pw")

    assert "first_gem" not in {a.key for a in check_achievements(user)}

    GemTransaction.objects.create(user=user, amount=2, rule_key="cardio_duration")
    assert "first_gem" in {a.key for a in check_achievements(user)}


# ---------------------------------------------------------------------------
# Strength and cardio achievements
# ---------------------------------------------------------------------------


def _confirmed_workout(user, day=1):
    when = dt.datetime(2026, 1, day, 8, 0, tzinfo=dt.timezone.utc)
    return Workout.objects.create(user=user, date=when, confirmed_at=when)


def _strength(workout, movement, sets, reps, weight=None):
    from unsphere.units import u
    from workouts.models import StrengthExercise

    return StrengthExercise.objects.create(
        workout=workout,
        movement=movement,
        sets=sets,
        reps=reps,
        weight=(u(weight) if weight else None),
    )


NEW_KEYS = {
    "ten_strength",
    "fifty_strength",
    "hundred_sets",
    "five_hundred_reps",
    "thousand_reps",
    "ten_thousand_reps",
    "centurion",
    "five_movements",
    "five_k_lb",
    "ten_k_lb",
    "hundred_k_lb",
    "first_pr",
    "ten_prs",
    "fifty_strength_gems",
    "lift_25_lb",
    "lift_50_lb",
    "lift_100_lb",
    "one_plate",
    "two_plates",
    "three_plates",
    "four_plates",
    "ten_cardio",
    "fifty_cardio",
    "ten_miles",
    "half_marathon_miles",
    "marathon_miles",
    "fifty_miles",
    "hundred_miles",
    "one_hour_cardio",
    "five_hours_cardio",
    "day_of_cardio",
}


def test_new_definitions_registered():
    assert NEW_KEYS <= set(registry)


@pytest.mark.django_db
def test_strength_count_thresholds(django_user_model):
    user = django_user_model.objects.create_user(username="lifter", password="pw")
    squat = Movement.objects.create(name="squat", kind=Movement.STRENGTH)
    w = _confirmed_workout(user)
    for _ in range(9):
        _strength(w, squat, 3, 3)
    assert registry["ten_strength"].threshold(user) is False
    _strength(w, squat, 3, 3)
    assert registry["ten_strength"].threshold(user) is True


@pytest.mark.django_db
def test_sets_and_reps_thresholds(django_user_model):
    user = django_user_model.objects.create_user(username="reps", password="pw")
    squat = Movement.objects.create(name="squat", kind=Movement.STRENGTH)
    w = _confirmed_workout(user)
    _strength(w, squat, 49, 10)  # 49 sets, 490 reps
    assert registry["five_hundred_reps"].threshold(user) is False
    assert registry["hundred_sets"].threshold(user) is False

    # A second movement and a bodyweight entry both count toward the totals.
    pullup = Movement.objects.create(name="pull-up", kind=Movement.STRENGTH)
    _strength(_confirmed_workout(user, 2), pullup, 1, 10)  # 500 reps
    assert registry["five_hundred_reps"].threshold(user) is True
    assert registry["thousand_reps"].threshold(user) is False

    _strength(w, squat, 50, 10)  # 100 sets, 1000 reps
    assert registry["hundred_sets"].threshold(user) is True
    assert registry["thousand_reps"].threshold(user) is True
    assert registry["ten_thousand_reps"].threshold(user) is False


@pytest.mark.django_db
def test_centurion_adds_split_entries_within_one_workout(django_user_model):
    user = django_user_model.objects.create_user(username="cent", password="pw")
    squat = Movement.objects.create(name="squat", kind=Movement.STRENGTH)
    press = Movement.objects.create(name="press", kind=Movement.STRENGTH)
    adef = registry["centurion"]

    w1 = _confirmed_workout(user, 1)
    _strength(w1, squat, 5, 10)
    _strength(w1, press, 5, 10)  # different movement: doesn't add
    w2 = _confirmed_workout(user, 2)
    _strength(w2, squat, 5, 10)  # different workout: doesn't add
    assert adef.threshold(user) is False

    _strength(w1, squat, 7, 7)  # 50 + 49 = 99 squat reps in w1
    assert adef.threshold(user) is False

    _strength(w1, squat, 1, 1)  # 100 squat reps across three entries
    assert adef.threshold(user) is True


@pytest.mark.django_db
def test_five_movements_threshold(django_user_model):
    user = django_user_model.objects.create_user(username="variety", password="pw")
    w = _confirmed_workout(user)
    for i in range(4):
        m = Movement.objects.create(name=f"lift{i}", kind=Movement.STRENGTH)
        _strength(w, m, 1, 1)
        _strength(w, m, 1, 1)  # repeats don't add movements
    assert registry["five_movements"].threshold(user) is False
    _strength(w, Movement.objects.create(name="lift4", kind="strength"), 1, 1)
    assert registry["five_movements"].threshold(user) is True


@pytest.mark.django_db
def test_gem_credit_thresholds(django_user_model):
    user = django_user_model.objects.create_user(username="credits", password="pw")
    assert registry["five_k_lb"].threshold(user) is False
    GemTransaction.objects.create(
        user=user, amount=1, rule_key="strength_volume", category="strength"
    )
    assert registry["five_k_lb"].threshold(user) is True
    assert registry["ten_k_lb"].threshold(user) is False
    GemTransaction.objects.create(
        user=user, amount=1, rule_key="strength_volume", category="strength"
    )
    assert registry["ten_k_lb"].threshold(user) is True

    assert registry["first_pr"].threshold(user) is False
    GemTransaction.objects.create(
        user=user, amount=1, rule_key="strength_weight_pr", category="strength"
    )
    assert registry["first_pr"].threshold(user) is True

    GemTransaction.objects.create(
        user=user, amount=13, rule_key="cardio_distance", category="cardio"
    )
    assert registry["half_marathon_miles"].threshold(user) is True
    assert registry["marathon_miles"].threshold(user) is False

    GemTransaction.objects.create(
        user=user, amount=6, rule_key="cardio_duration", category="cardio"
    )
    assert registry["one_hour_cardio"].threshold(user) is True
    assert registry["five_hours_cardio"].threshold(user) is False


@pytest.mark.django_db
def test_heaviest_lift_milestones(django_user_model):
    user = django_user_model.objects.create_user(username="heavy", password="pw")
    squat = Movement.objects.create(name="squat", kind=Movement.STRENGTH)
    w = _confirmed_workout(user)
    _strength(w, squat, 1, 1)  # bodyweight: ignored
    _strength(w, squat, 1, 1, "5 meter")  # non-mass: ignored
    # 62 kg ≈ 136.7 lb: clears one plate (135) but not two.
    _strength(w, squat, 1, 1, "62 kilogram")

    earned = {a.key for a in check_achievements(user)}
    assert {"lift_25_lb", "lift_50_lb", "lift_100_lb", "one_plate"} <= earned
    assert "two_plates" not in earned
    # The per-check cache is cleared afterwards so later checks see new data.
    assert not hasattr(user, "_achievement_check_cache")

    _strength(w, squat, 1, 1, "225 pound")
    assert "two_plates" in {a.key for a in check_achievements(user)}


@pytest.mark.django_db
def test_resistance_weight_does_not_count_as_heaviest_lift(django_user_model):
    user = django_user_model.objects.create_user(username="grip", password="pw")
    grip = Movement.objects.create(
        name="grip trainer", kind=Movement.STRENGTH, weight_is_load=False
    )
    curl = Movement.objects.create(name="wrist curl", kind=Movement.STRENGTH)
    w = _confirmed_workout(user)
    _strength(w, grip, 1, 20, "22.5 kilogram")  # ~49.6 lb of spring resistance
    _strength(w, curl, 1, 15, "10 pound")

    earned = {a.key for a in check_achievements(user)}
    assert "lift_25_lb" not in earned


@pytest.mark.django_db
def test_strength_gems_feed_achievements_end_to_end(django_user_model):
    from gems.middleware import grant_gems

    user = django_user_model.objects.create_user(username="e2e", password="pw")
    squat = Movement.objects.create(name="squat", kind=Movement.STRENGTH)
    _strength(_confirmed_workout(user, 1), squat, 5, 10, "100 pound")  # 5000 lb
    _strength(_confirmed_workout(user, 2), squat, 5, 10, "110 pound")  # 5500 lb

    grant_gems(user)
    earned = {a.key for a in check_achievements(user)}

    assert "ten_k_lb" in earned
    assert "first_pr" in earned
    assert "hundred_k_lb" not in earned
