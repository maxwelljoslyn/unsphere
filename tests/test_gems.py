import datetime as dt
from zoneinfo import ZoneInfo

import pytest
from django.db.models import Sum

from gems.gems import GemRuleDef
from gems.middleware import gem_balance, grant_gems
from gems.models import GemTransaction
from unsphere.units import u


def _rule_total(user, rule_key):
    return (
        GemTransaction.objects.filter(user=user, rule_key=rule_key).aggregate(
            t=Sum("amount")
        )["t"]
        or 0
    )


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


def test_registration(gem_registry):
    rule = GemRuleDef(
        key="r1",
        name="R1",
        category="cardio",
        entitled=lambda user: 0,
        registry=gem_registry,
    )
    assert gem_registry["r1"] is rule


def test_duplicate_key_raises(gem_registry):
    GemRuleDef(
        key="dup",
        name="First",
        category="cardio",
        entitled=lambda user: 0,
        registry=gem_registry,
    )
    with pytest.raises(ValueError, match="dup"):
        GemRuleDef(
            key="dup",
            name="Second",
            category="cardio",
            entitled=lambda user: 0,
            registry=gem_registry,
        )


def test_entitled_not_called_at_construction(gem_registry):
    called = []
    GemRuleDef(
        key="no_call",
        name="No Call",
        category="cardio",
        entitled=lambda user: called.append(True) or 0,
        registry=gem_registry,
    )
    assert called == []


# ---------------------------------------------------------------------------
# Granting / ledger
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_grant_creates_ledger_row(gem_registry, django_user_model):
    user = django_user_model.objects.create_user(username="g1", password="x")
    GemRuleDef(
        key="five",
        name="Five",
        category="cardio",
        entitled=lambda user: 5,
        registry=gem_registry,
    )

    granted = grant_gems(user, reg=gem_registry)

    assert granted == 5
    row = GemTransaction.objects.get(user=user, rule_key="five")
    assert row.amount == 5
    assert row.category == "cardio"


@pytest.mark.django_db
def test_grant_is_idempotent(gem_registry, django_user_model):
    user = django_user_model.objects.create_user(username="g2", password="x")
    GemRuleDef(
        key="flat",
        name="Flat",
        category="cardio",
        entitled=lambda user: 3,
        registry=gem_registry,
    )

    assert grant_gems(user, reg=gem_registry) == 3
    assert grant_gems(user, reg=gem_registry) == 0
    assert GemTransaction.objects.filter(user=user).count() == 1


@pytest.mark.django_db
def test_grant_credits_only_the_increase(gem_registry, django_user_model):
    user = django_user_model.objects.create_user(username="g3", password="x")
    entitled = {"n": 2}
    GemRuleDef(
        key="grow",
        name="Grow",
        category="cardio",
        entitled=lambda user: entitled["n"],
        registry=gem_registry,
    )

    assert grant_gems(user, reg=gem_registry) == 2
    entitled["n"] = 5
    assert grant_gems(user, reg=gem_registry) == 3
    assert gem_balance(user) == 5


@pytest.mark.django_db
def test_spend_does_not_lower_the_high_water_mark(gem_registry, django_user_model):
    user = django_user_model.objects.create_user(username="g4", password="x")
    GemRuleDef(
        key="hw",
        name="HW",
        category="cardio",
        entitled=lambda user: 4,
        registry=gem_registry,
    )

    assert grant_gems(user, reg=gem_registry) == 4
    # A future sink spends 3 gems: a negative ledger entry, no rule_key.
    GemTransaction.objects.create(user=user, amount=-3)
    assert gem_balance(user) == 1

    # The rule already awarded its 4; the spend must not make it re-award.
    assert grant_gems(user, reg=gem_registry) == 0
    assert gem_balance(user) == 1


# ---------------------------------------------------------------------------
# Ledger page (gem-list view)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_gem_list_requires_login(client):
    from django.urls import reverse

    resp = client.get(reverse("gem-list"))
    assert resp.status_code == 302
    assert "/accounts/login/" in resp.url


@pytest.mark.django_db
def test_gem_list_no_gems_is_not_found(client, django_user_model):
    from django.urls import reverse

    user = django_user_model.objects.create_user(username="broke", password="x")
    client.force_login(user)
    # A user who has never earned a gem hasn't unlocked the pill in the nav, so
    # the page must 404 to match, rather than show an empty ledger they have no
    # link to.
    assert client.get(reverse("gem-list")).status_code == 404


@pytest.mark.django_db
def test_gem_list_shown_when_user_has_gems(client, django_user_model):
    from django.urls import reverse

    user = django_user_model.objects.create_user(username="rich", password="x")
    GemTransaction.objects.create(
        user=user, amount=3, rule_key="seed", category="cardio"
    )
    client.force_login(user)
    assert client.get(reverse("gem-list")).status_code == 200


@pytest.mark.django_db
def test_gem_list_still_shown_when_balance_fully_spent(client, django_user_model):
    from django.urls import reverse

    user = django_user_model.objects.create_user(username="spent", password="x")
    GemTransaction.objects.create(
        user=user, amount=3, rule_key="seed", category="cardio"
    )
    GemTransaction.objects.create(user=user, amount=-3)
    client.force_login(user)
    # Balance is zero but the user has earned gems before, so the page stays
    # reachable — eligibility tracks lifetime earnings, not the spendable
    # balance (the nav pill likewise stays visible, reading 0).
    assert client.get(reverse("gem-list")).status_code == 200


# ---------------------------------------------------------------------------
# Seed rules (against the real global registry)
# ---------------------------------------------------------------------------


@pytest.fixture
def cardio_movement(db):
    from workouts.models import Movement

    return Movement.objects.create(name="cycling", kind=Movement.CARDIO)


def _workout(user, when, tz="UTC", confirmed=True):
    from workouts.models import Workout

    # Confirmed by default: only confirmed workouts count toward gems, so the
    # seed-rule tests below confirm theirs to exercise the counting paths.
    return Workout.objects.create(
        user=user,
        date=when,
        timezone=tz,
        confirmed_at=(when if confirmed else None),
    )


@pytest.mark.django_db
def test_seed_cardio_distance_one_gem_per_mile(django_user_model, cardio_movement):
    from workouts.models import CardioExercise

    user = django_user_model.objects.create_user(username="s1", password="x")
    w = _workout(user, dt.datetime(2026, 6, 14, 12, 0, tzinfo=ZoneInfo("UTC")))
    CardioExercise.objects.create(
        workout=w, movement=cardio_movement, distance=u("3.4 mile")
    )

    grant_gems(user)

    assert _rule_total(user, "cardio_distance") == 3  # floor(3.4)


@pytest.mark.django_db
def test_seed_cardio_distance_sums_and_converts_units(
    django_user_model, cardio_movement
):
    from workouts.models import CardioExercise

    user = django_user_model.objects.create_user(username="s2", password="x")
    w = _workout(user, dt.datetime(2026, 6, 14, 12, 0, tzinfo=ZoneInfo("UTC")))
    CardioExercise.objects.create(
        workout=w, movement=cardio_movement, distance=u("1 mile")
    )
    # ~1.6 km ≈ 1 mile, so the cumulative total clears the 2-mile threshold.
    CardioExercise.objects.create(
        workout=w, movement=cardio_movement, distance=u("1700 meter")
    )

    grant_gems(user)

    assert _rule_total(user, "cardio_distance") == 2


@pytest.mark.django_db
def test_seed_cardio_duration_one_gem_per_ten_minutes(
    django_user_model, cardio_movement
):
    from workouts.models import CardioExercise

    user = django_user_model.objects.create_user(username="s3", password="x")
    w = _workout(user, dt.datetime(2026, 6, 14, 12, 0, tzinfo=ZoneInfo("UTC")))
    CardioExercise.objects.create(
        workout=w, movement=cardio_movement, duration=u("35 min")
    )

    grant_gems(user)

    assert _rule_total(user, "cardio_duration") == 3  # 35 // 10


@pytest.mark.django_db
def test_seed_active_days_counts_distinct_local_days(django_user_model):
    user = django_user_model.objects.create_user(username="s4", password="x")
    # Two workouts on the same local (UTC) day → one active day.
    _workout(user, dt.datetime(2026, 6, 14, 8, 0, tzinfo=ZoneInfo("UTC")))
    _workout(user, dt.datetime(2026, 6, 14, 20, 0, tzinfo=ZoneInfo("UTC")))
    # A different local day → a second.
    _workout(user, dt.datetime(2026, 6, 15, 9, 0, tzinfo=ZoneInfo("UTC")))

    grant_gems(user)

    assert _rule_total(user, "active_days") == 2


@pytest.mark.django_db
def test_draft_workout_does_not_count_until_confirmed(
    django_user_model, cardio_movement
):
    from workouts.models import CardioExercise

    user = django_user_model.objects.create_user(username="s6", password="x")
    w = _workout(
        user,
        dt.datetime(2026, 6, 14, 12, 0, tzinfo=ZoneInfo("UTC")),
        confirmed=False,
    )
    CardioExercise.objects.create(
        workout=w, movement=cardio_movement, distance=u("5 mile")
    )

    grant_gems(user)
    assert gem_balance(user) == 0  # draft: nothing counts yet

    w.confirmed_at = w.date
    w.save(update_fields=["confirmed_at"])
    grant_gems(user)
    assert _rule_total(user, "cardio_distance") == 5
    assert _rule_total(user, "active_days") == 1


@pytest.mark.django_db
def test_seed_active_days_uses_the_workouts_timezone(django_user_model):
    user = django_user_model.objects.create_user(username="s5", password="x")
    # 02:00 UTC is still the previous calendar day in Los Angeles (UTC-7/8),
    # so this counts as a distinct local day from a midday-UTC workout.
    _workout(
        user,
        dt.datetime(2026, 6, 14, 2, 0, tzinfo=ZoneInfo("UTC")),
        tz="America/Los_Angeles",
    )
    _workout(
        user,
        dt.datetime(2026, 6, 14, 18, 0, tzinfo=ZoneInfo("UTC")),
        tz="America/Los_Angeles",
    )

    grant_gems(user)

    assert _rule_total(user, "active_days") == 2


# ---------------------------------------------------------------------------
# Strength rules
# ---------------------------------------------------------------------------


@pytest.fixture
def squat(db):
    from workouts.models import Movement

    return Movement.objects.create(name="squat", kind=Movement.STRENGTH)


@pytest.fixture
def press(db):
    from workouts.models import Movement

    return Movement.objects.create(name="overhead press", kind=Movement.STRENGTH)


def _lift(workout, movement, sets, reps, weight=None):
    from workouts.models import StrengthExercise

    return StrengthExercise.objects.create(
        workout=workout,
        movement=movement,
        sets=sets,
        reps=reps,
        weight=(u(weight) if weight else None),
    )


def _day(n):
    return dt.datetime(2026, 6, n, 12, 0, tzinfo=ZoneInfo("UTC"))


@pytest.mark.django_db
def test_strength_totals_add_across_movements(django_user_model, squat, press):
    user = django_user_model.objects.create_user(username="st1", password="x")
    w = _workout(user, _day(1))
    _lift(w, squat, 6, 10, "50 pound")  # 6 sets, 60 reps, 3000 lb
    _lift(w, press, 5, 10, "40 pound")  # 5 sets, 50 reps, 2000 lb

    grant_gems(user)

    assert _rule_total(user, "strength_sets") == 1  # 11 // 10
    assert _rule_total(user, "strength_reps") == 1  # 110 // 100
    assert _rule_total(user, "strength_volume") == 1  # 5000 // 5000


@pytest.mark.django_db
def test_strength_bodyweight_counts_sets_and_reps_but_not_volume(
    django_user_model, squat
):
    user = django_user_model.objects.create_user(username="st2", password="x")
    w = _workout(user, _day(1))
    _lift(w, squat, 10, 10)  # no weight

    grant_gems(user)

    assert _rule_total(user, "strength_sets") == 1
    assert _rule_total(user, "strength_reps") == 1
    assert _rule_total(user, "strength_volume") == 0


@pytest.mark.django_db
def test_strength_non_mass_weight_is_skipped(django_user_model, squat):
    user = django_user_model.objects.create_user(username="st3", password="x")
    _lift(_workout(user, _day(1)), squat, 3, 10, "100 pound")
    # A non-mass "weight" can't count toward poundage or records.
    _lift(_workout(user, _day(2)), squat, 100, 100, "5 meter")

    grant_gems(user)

    assert _rule_total(user, "strength_volume") == 0  # only 3000 lb counts
    assert _rule_total(user, "strength_weight_pr") == 0
    assert _rule_total(user, "strength_volume_pr") == 0


@pytest.mark.django_db
def test_resistance_weight_skips_poundage_and_volume_prs(django_user_model):
    from workouts.models import Movement

    grip = Movement.objects.create(
        name="grip trainer", kind=Movement.STRENGTH, weight_is_load=False
    )
    user = django_user_model.objects.create_user(username="grip", password="x")
    _lift(_workout(user, _day(1)), grip, 1, 20, "22.5 kilogram")
    _lift(_workout(user, _day(2)), grip, 10, 20, "22.5 kilogram")  # ~9900 lb
    _lift(_workout(user, _day(3)), grip, 1, 20, "25 kilogram")

    grant_gems(user)

    assert _rule_total(user, "strength_volume") == 0
    assert _rule_total(user, "strength_volume_pr") == 0
    # A stiffer setting is still a real heaviest-weight record for the movement.
    assert _rule_total(user, "strength_weight_pr") == 1
    # Sets and reps still count.
    assert _rule_total(user, "strength_sets") == 1
    assert _rule_total(user, "strength_reps") == 2


@pytest.mark.django_db
def test_strength_kg_converted_to_lb(django_user_model, squat):
    user = django_user_model.objects.create_user(username="st4", password="x")
    # 100 kg ≈ 220.5 lb; 5 × 5 × 220.5 ≈ 5512 lb → one volume gem.
    _lift(_workout(user, _day(1)), squat, 5, 5, "100 kilogram")
    # 101 lb would beat a raw "100" but not 100 kg once converted.
    _lift(_workout(user, _day(2)), squat, 1, 1, "101 pound")

    grant_gems(user)

    assert _rule_total(user, "strength_volume") == 1
    assert _rule_total(user, "strength_weight_pr") == 0


@pytest.mark.django_db
def test_first_log_and_ties_are_not_records(django_user_model, squat):
    user = django_user_model.objects.create_user(username="st5", password="x")
    _lift(_workout(user, _day(1)), squat, 3, 10, "100 pound")  # first: baseline
    _lift(_workout(user, _day(2)), squat, 3, 10, "100 pound")  # tie

    grant_gems(user)

    assert _rule_total(user, "strength_weight_pr") == 0
    assert _rule_total(user, "strength_volume_pr") == 0

    _lift(_workout(user, _day(3)), squat, 3, 10, "105 pound")
    grant_gems(user)

    assert _rule_total(user, "strength_weight_pr") == 1
    assert _rule_total(user, "strength_volume_pr") == 1


@pytest.mark.django_db
def test_records_capped_per_rule_per_movement_per_workout(
    django_user_model, squat, press
):
    user = django_user_model.objects.create_user(username="st6", password="x")
    w1 = _workout(user, _day(1))
    _lift(w1, squat, 1, 5, "100 pound")
    _lift(w1, press, 1, 5, "50 pound")

    w2 = _workout(user, _day(2))
    # Two squat rows that each beat the old best: still one squat record.
    _lift(w2, squat, 1, 5, "110 pound")
    _lift(w2, squat, 1, 5, "120 pound")
    # A press record in the same workout earns its own.
    _lift(w2, press, 1, 5, "55 pound")

    grant_gems(user)

    assert _rule_total(user, "strength_weight_pr") == 2
    assert _rule_total(user, "strength_volume_pr") == 2

    # The running best is the workout's best (120), so 115 isn't a record.
    _lift(_workout(user, _day(3)), squat, 1, 5, "115 pound")
    grant_gems(user)
    assert _rule_total(user, "strength_weight_pr") == 2


@pytest.mark.django_db
def test_volume_and_weight_records_are_independent(django_user_model, squat):
    user = django_user_model.objects.create_user(username="st7", password="x")
    _lift(_workout(user, _day(1)), squat, 3, 10, "100 pound")  # 3000 lb
    # More volume at a lighter weight: volume record only.
    _lift(_workout(user, _day(2)), squat, 5, 10, "80 pound")  # 4000 lb

    grant_gems(user)

    assert _rule_total(user, "strength_volume_pr") == 1
    assert _rule_total(user, "strength_weight_pr") == 0


@pytest.mark.django_db
def test_strength_draft_workout_does_not_count(django_user_model, squat):
    user = django_user_model.objects.create_user(username="st8", password="x")
    _lift(_workout(user, _day(1), confirmed=False), squat, 10, 10, "100 pound")

    grant_gems(user)

    assert gem_balance(user) == 0
