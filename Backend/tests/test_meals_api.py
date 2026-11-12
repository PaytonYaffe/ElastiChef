"""Tests for the meal log endpoints in app/routes/meals.py, including the
optional nutrients beyond calories and protein.

`today` pins the date the API sees, so day boundaries can be tested.

Needs the Postgres container (`docker compose up -d`); skips without it.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import select

import app.routes.meals as meals_module
from app.extensions import db
from app.models.meal import EXTRA_NUTRIENTS, MealLog
from app.models.recipe import Recipe

pytestmark = pytest.mark.db

TODAY = date(2026, 11, 11)

# A recipe card's per_serving, as /api/ask returns it, plus the two it doesn't have.
NUTRIENTS = {"fat_g": 21.5, "carbs_g": 48.0, "fiber_g": 6.2, "sugars_g": 9.1, "sodium_mg": 812,
             "saturated_fat_g": 7.3, "cholesterol_mg": 95}


@pytest.fixture
def today(monkeypatch):
    monkeypatch.setattr(meals_module, "_today", lambda: TODAY)
    return TODAY


@pytest.fixture
def cook(make_client, today):
    return make_client("cook")


def log(client, **fields):
    body = {"name": "Chili", "calories": 600, "protein": 35, **fields}
    return client.post("/api/meals", json=body)


def day(client, when: date | None = None) -> dict:
    query = f"?date={when.isoformat()}" if when else ""
    return client.get(f"/api/meals{query}").get_json()


# --- login and ownership ---

@pytest.mark.parametrize("method, path", [
    ("get", "/api/meals"),
    ("get", "/api/meals/history"),
    ("post", "/api/meals"),
    ("delete", "/api/meals/1"),
    ("delete", "/api/meals"),
])
def test_every_route_requires_login(client, method, path):
    assert getattr(client, method)(path, json={"name": "x", "calories": 1}).status_code == 401


def test_users_only_see_and_delete_their_own_meals(cook, make_client):
    other = make_client("other")
    mine = log(cook, name="Mine").get_json()
    log(other, name="Theirs")

    assert [m["name"] for m in day(cook)["meals"]] == ["Mine"]
    assert other.delete(f"/api/meals/{mine['id']}").status_code == 404
    assert [m["name"] for m in day(cook)["meals"]] == ["Mine"]


# --- create and read ---

def test_log_meal_with_calories_and_protein_only(cook):
    resp = log(cook, meal_type="dinner")
    assert resp.status_code == 201
    meal = resp.get_json()
    assert (meal["name"], meal["calories"], meal["protein"], meal["meal_type"], meal["date"]) == \
        ("Chili", 600, 35, "dinner", TODAY.isoformat())
    # the new nutrients read as not recorded, not as zero
    assert {n: meal[n] for n in EXTRA_NUTRIENTS} == dict.fromkeys(EXTRA_NUTRIENTS)


def test_log_meal_with_every_nutrient(cook):
    meal = log(cook, **NUTRIENTS).get_json()
    assert {n: meal[n] for n in EXTRA_NUTRIENTS} == {n: float(v) for n, v in NUTRIENTS.items()}

    stored = db.session.get(MealLog, meal["id"])
    assert stored.sodium_mg == 812.0 and stored.saturated_fat_g == 7.3


def test_log_meal_with_some_nutrients_and_explicit_nulls(cook):
    meal = log(cook, fat_g=10, sodium_mg=None).get_json()
    assert (meal["fat_g"], meal["sodium_mg"], meal["carbs_g"]) == (10.0, None, None)


def test_zero_is_kept_as_zero_not_null(cook):
    meal = log(cook, sugars_g=0).get_json()
    assert meal["sugars_g"] == 0.0


def test_log_meal_from_a_recipe(cook, session):
    recipe = Recipe(title="Chili", ingredients="x", directions="y")
    session.add(recipe)
    session.commit()
    meal = log(cook, recipe_id=recipe.id, fat_g=12.5).get_json()
    assert (meal["recipe_id"], meal["fat_g"]) == (recipe.id, 12.5)


def test_log_meal_for_a_missing_recipe_is_404(cook):
    assert log(cook, recipe_id=999).status_code == 404


def test_log_meal_on_a_past_day(cook):
    yesterday = TODAY - timedelta(days=1)
    log(cook, date=yesterday.isoformat(), fiber_g=4)
    assert day(cook)["meals"] == []
    assert day(cook, yesterday)["meals"][0]["fiber_g"] == 4.0


# --- validation ---

@pytest.mark.parametrize("value", [-1, -0.5, 100_001, "12", True, [3], {"g": 1}])
@pytest.mark.parametrize("field", EXTRA_NUTRIENTS)
def test_bad_nutrient_values_are_rejected(cook, field, value):
    resp = log(cook, **{field: value})
    assert resp.status_code == 400
    assert field in resp.get_json()["error"]
    assert db.session.scalar(select(MealLog.id)) is None  # nothing saved


@pytest.mark.parametrize("raw", ["NaN", "Infinity"])
def test_non_finite_nutrients_are_rejected(cook, raw):
    # Flask's JSON parser accepts NaN and Infinity, which aren't valid nutrient amounts.
    resp = cook.post("/api/meals", data=f'{{"name": "x", "calories": 1, "fat_g": {raw}}}',
                     content_type="application/json")
    assert resp.status_code == 400


@pytest.mark.parametrize("fields, message", [
    ({"name": ""}, "name"),
    ({"calories": -5}, "calories"),
    ({"protein": 12.5}, "protein"),           # calories and protein stay whole numbers
    ({"calories": 0, "protein": 0, "fat_g": 30}, "calories, protein"),
    ({"meal_type": "brunch"}, "meal_type"),
    ({"date": (TODAY + timedelta(days=1)).isoformat()}, "future"),
])
def test_existing_rules_still_apply(cook, fields, message):
    resp = log(cook, **fields)
    assert resp.status_code == 400
    assert message in resp.get_json()["error"]


def test_boundary_values_are_accepted(cook):
    meal = log(cook, fat_g=0, sodium_mg=100_000).get_json()
    assert (meal["fat_g"], meal["sodium_mg"]) == (0.0, 100_000.0)


# --- totals and history ---

def test_day_totals_sum_only_the_meals_that_recorded_a_nutrient(cook):
    log(cook, name="Breakfast", calories=400, protein=20, fat_g=10.25, sodium_mg=300)
    log(cook, name="Lunch", calories=700, protein=40, fat_g=20.1)
    log(cook, name="Snack", calories=150, protein=5)

    totals = day(cook)["totals"]
    assert (totals["calories"], totals["protein"]) == (1250, 65)
    assert totals["fat_g"] == 30.4          # 10.25 + 20.1, rounded to 0.1
    assert totals["sodium_mg"] == 300.0     # only breakfast recorded it
    assert totals["fiber_g"] is None        # nobody recorded it


def test_empty_day_totals(cook):
    totals = day(cook)["totals"]
    assert totals == {"calories": 0, "protein": 0, **dict.fromkeys(EXTRA_NUTRIENTS)}


def test_history_includes_the_nutrients_per_day(cook):
    yesterday = TODAY - timedelta(days=1)
    log(cook, calories=500, protein=30, fat_g=12, date=yesterday.isoformat())
    log(cook, calories=300, protein=10, fat_g=8.55, carbs_g=40)
    log(cook, calories=200, protein=10)

    days = cook.get("/api/meals/history?days=3").get_json()["days"]
    assert [d["date"] for d in days] == [(TODAY - timedelta(days=i)).isoformat() for i in (2, 1, 0)]
    empty, past, now = days
    assert empty == {"date": empty["date"], "calories": 0, "protein": 0, "meals": 0,
                     **dict.fromkeys(EXTRA_NUTRIENTS)}
    assert (past["calories"], past["fat_g"], past["carbs_g"], past["meals"]) == (500, 12.0, None, 1)
    assert (now["calories"], now["protein"], now["fat_g"], now["carbs_g"], now["meals"]) == \
        (500, 20, 8.6, 40.0, 2)


# --- delete ---

def test_delete_meal_updates_the_totals(cook):
    keep = log(cook, name="Keep", fat_g=5).get_json()
    drop = log(cook, name="Drop", fat_g=20).get_json()
    assert cook.delete(f"/api/meals/{drop['id']}").status_code == 204
    data = day(cook)
    assert [m["id"] for m in data["meals"]] == [keep["id"]]
    assert data["totals"]["fat_g"] == 5.0


def test_delete_missing_meal_is_404(cook):
    assert cook.delete("/api/meals/999").status_code == 404


def test_clear_day_removes_only_that_day(cook):
    yesterday = TODAY - timedelta(days=1)
    log(cook, date=yesterday.isoformat(), fat_g=1)
    log(cook, fat_g=2)
    assert cook.delete("/api/meals").status_code == 204
    assert day(cook)["meals"] == []
    assert len(day(cook, yesterday)["meals"]) == 1
