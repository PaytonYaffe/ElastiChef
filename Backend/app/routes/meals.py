"""The logged-in user's meal log: what they ate, day by day.

Every route needs login and only touches the logged-in user's meals.

    GET    /api/meals            ?date=YYYY-MM-DD      ->  {"date", "meals": [meal, ...], "totals"}
    GET    /api/meals/history    ?days=7&end=YYYY-MM-DD ->  {"days": [{"date", "calories", "protein", <nutrients>, "meals"}, ...]}
    POST   /api/meals            {"name", "calories", "protein", <nutrients>?, "meal_type"?, "recipe_id"?, "date"?}
                                                        ->  201 meal
    DELETE /api/meals/<id>                              ->  204
    DELETE /api/meals            ?date=YYYY-MM-DD       ->  204   clears that day ("Reset day")

meal:   {"id", "recipe_id", "name", "calories", "protein", <nutrients>, "meal_type", "date", "logged_at"}
totals: {"calories", "protein", <nutrients>}

<nutrients> are optional: "fat_g", "carbs_g", "fiber_g", "sugars_g", "sodium_mg",
"saturated_fat_g", "cholesterol_mg", the names /api/ask's per_serving uses. Each
is a number from 0 to 100,000 (decimals allowed) or null for "not recorded". A
total or day sums only the meals that recorded it, and is null if none did.

`date` defaults to today in GOAL_TIMEZONE, so "today" means the same day here
as it does for goals. Meals can be logged on past days but not future ones.

A day's calorie and protein progress is the sum of its meals. The UI reads
goal *targets* from /api/goals and progress from here.
"""

import math
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user
from sqlalchemy import delete, func, select

from app.extensions import db
from app.models.meal import EXTRA_NUTRIENTS, MEAL_TYPES, MealLog
from app.models.recipe import Recipe
from app.routes._helpers import is_int, require_login

bp = Blueprint("meals", __name__, url_prefix="/api/meals")

MAX_NAME_CHARS = MealLog.name.type.length
# Far above any real meal; keeps a day's sum nowhere near INTEGER's limit.
MAX_NUMBER = 100_000
MAX_HISTORY_DAYS = 90


require_login(bp)


def _today() -> date:
    return datetime.now(ZoneInfo(current_app.config["GOAL_TIMEZONE"])).date()


def _parse_date(value, *, field: str = "date") -> tuple[date | None, str | None]:
    """A YYYY-MM-DD string, not after today. None/missing means today."""
    if value is None:
        return _today(), None
    if not isinstance(value, str):
        return None, f"'{field}' must be a date like 2026-10-20."
    try:
        day = date.fromisoformat(value)
    except ValueError:
        return None, f"'{field}' must be a date like 2026-10-20."
    if day > _today():
        return None, f"'{field}' can't be in the future."
    return day, None


def _number(body: dict, field: str) -> tuple[int | None, str | None]:
    value = body.get(field, 0)
    # Accept 12.0 from a JS number input, but not 12.5: goals are whole numbers too.
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if not is_int(value) or not 0 <= value <= MAX_NUMBER:
        return None, f"'{field}' must be a whole number from 0 to {MAX_NUMBER}."
    return value, None


def _optional_number(body: dict, field: str) -> tuple[float | None, str | None]:
    """A nutrient beyond calories and protein: decimals allowed, missing or null means not recorded."""
    value = body.get(field)
    if value is None:
        return None, None
    if (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
            or not 0 <= value <= MAX_NUMBER):
        return None, f"'{field}' must be a number from 0 to {MAX_NUMBER}, or null."
    return float(value), None


def _validate_meal(body) -> tuple[dict, str | None]:
    if not isinstance(body, dict):
        return {}, "Request body must be a JSON object."

    name = body.get("name")
    if not isinstance(name, str) or not name.strip():
        return {}, "'name' must be a non-empty string."
    name = name.strip()
    if len(name) > MAX_NAME_CHARS:
        return {}, f"'name' must be at most {MAX_NAME_CHARS} characters."

    calories, error = _number(body, "calories")
    if error:
        return {}, error
    protein, error = _number(body, "protein")
    if error:
        return {}, error
    if calories == 0 and protein == 0:
        return {}, "Enter calories, protein, or both."

    extras = {}
    for field in EXTRA_NUTRIENTS:
        extras[field], error = _optional_number(body, field)
        if error:
            return {}, error

    meal_type = body.get("meal_type", "snack")
    if meal_type not in MEAL_TYPES:
        return {}, f"'meal_type' must be one of: {', '.join(MEAL_TYPES)}."

    recipe_id = body.get("recipe_id")
    if recipe_id is not None and not is_int(recipe_id):
        return {}, "'recipe_id' must be a recipe id or null."

    day, error = _parse_date(body.get("date"))
    if error:
        return {}, error

    return {"name": name, "calories": calories, "protein_g": protein, "meal_type": meal_type,
            "recipe_id": recipe_id, "eaten_on": day, **extras}, None


def _day_meals(day: date) -> list[MealLog]:
    return db.session.scalars(
        select(MealLog)
        .where(MealLog.user_id == current_user.id, MealLog.eaten_on == day)
        .order_by(MealLog.logged_at, MealLog.id)).all()


def _sum_known(values) -> float | None:
    """Sum of the values that aren't null, or null if none are known."""
    known = [v for v in values if v is not None]
    return round(sum(known), 1) if known else None


def _totals(meals: list[MealLog]) -> dict:
    return {"calories": sum(m.calories for m in meals), "protein": sum(m.protein_g for m in meals),
            **{n: _sum_known(getattr(m, n) for m in meals) for n in EXTRA_NUTRIENTS}}


@bp.get("")
def list_meals():
    day, error = _parse_date(request.args.get("date"))
    if error:
        return jsonify(error=error), 400
    meals = _day_meals(day)
    return jsonify(date=day.isoformat(), meals=[m.to_dict() for m in meals], totals=_totals(meals))


@bp.get("/history")
def history():
    days_param = request.args.get("days", "7")
    if not (days_param.isascii() and days_param.isdigit()) or not 1 <= int(days_param) <= MAX_HISTORY_DAYS:
        return jsonify(error=f"'days' must be a whole number from 1 to {MAX_HISTORY_DAYS}."), 400
    end, error = _parse_date(request.args.get("end"), field="end")
    if error:
        return jsonify(error=error), 400
    start = end - timedelta(days=int(days_param) - 1)

    # SQL's sum skips nulls, and is null when every value is: the same rule as _sum_known.
    rows = db.session.execute(
        select(MealLog.eaten_on, func.sum(MealLog.calories), func.sum(MealLog.protein_g), func.count(),
               *(func.sum(getattr(MealLog, n)) for n in EXTRA_NUTRIENTS))
        .where(MealLog.user_id == current_user.id, MealLog.eaten_on.between(start, end))
        .group_by(MealLog.eaten_on)).all()
    by_day = {
        row[0]: {"calories": int(row[1]), "protein": int(row[2]), "meals": row[3],
                 **{n: None if v is None else round(v, 1) for n, v in zip(EXTRA_NUTRIENTS, row[4:])}}
        for row in rows
    }
    empty = {"calories": 0, "protein": 0, "meals": 0, **dict.fromkeys(EXTRA_NUTRIENTS)}

    # One entry per day, empty days included, so the chart has no gaps.
    days = []
    for i in range(int(days_param)):
        d = start + timedelta(days=i)
        days.append({"date": d.isoformat(), **by_day.get(d, empty)})
    return jsonify(days=days)


@bp.post("")
def add_meal():
    fields, error = _validate_meal(request.get_json(silent=True))
    if error:
        return jsonify(error=error), 400

    if fields["recipe_id"] is not None:
        # Someone else's private recipe looks missing, the same as in /api/recipes.
        visible = db.session.scalar(select(Recipe.id).where(
            Recipe.id == fields["recipe_id"], Recipe.visible_to(current_user.id)))
        if visible is None:
            return jsonify(error=f"Recipe {fields['recipe_id']} not found."), 404

    meal = MealLog(user_id=current_user.id, **fields)
    db.session.add(meal)
    db.session.commit()
    return jsonify(meal.to_dict()), 201


@bp.delete("/<int:meal_id>")
def delete_meal(meal_id: int):
    meal = db.session.get(MealLog, meal_id)
    # Someone else's meal answers 404, like a missing one.
    if meal is None or meal.user_id != current_user.id:
        return jsonify(error=f"Meal {meal_id} not found."), 404
    db.session.delete(meal)
    db.session.commit()
    return "", 204


@bp.delete("")
def clear_day():
    day, error = _parse_date(request.args.get("date"))
    if error:
        return jsonify(error=error), 400
    db.session.execute(delete(MealLog).where(MealLog.user_id == current_user.id, MealLog.eaten_on == day))
    db.session.commit()
    return "", 204