"""Daily goals, e.g. 2000 calories or 120 g of protein.

Every route needs login and only touches the logged-in user's goals.

    GET    /api/goals                                 ->  {"goals": [goal, ...], "date": "YYYY-MM-DD"}
    PUT    /api/goals/<name>          {"value"}       ->  goal (201 if it's new)
    DELETE /api/goals/<name>                          ->  204
    POST   /api/goals/<name>/progress {"amount"}      ->  goal   adds to today's progress (negative undoes)
    PUT    /api/goals/<name>/progress {"progress"}    ->  goal   sets today's progress
    POST   /api/goals/reset                           ->  {"goals": [...], "date"}   today's progress to 0

goal: {"name", "value", "progress", "date"}

Progress starts over at midnight in GOAL_TIMEZONE without any scheduled job:
each goal remembers which day its progress belongs to, and any other day reads
as 0 (see `UserGoal`).
"""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models.user import UserGoal
from app.routes._helpers import is_int, require_login

bp = Blueprint("goals", __name__, url_prefix="/api/goals")

MAX_NAME_CHARS = UserGoal.goal_name.type.length
# Large enough for any real daily target, small enough to stay far from
# Postgres INTEGER's limit when added up.
MAX_NUMBER = 1_000_000


require_login(bp)


def _today() -> date:
    return datetime.now(ZoneInfo(current_app.config["GOAL_TIMEZONE"])).date()


def _number(body, field: str, *, minimum: int) -> tuple[int | None, str | None]:
    """Read an integer `field` from a JSON object body, between `minimum` and MAX_NUMBER."""
    if not isinstance(body, dict):
        return None, "Request body must be a JSON object."
    value = body.get(field)
    if not is_int(value) or not minimum <= value <= MAX_NUMBER:
        return None, f"'{field}' must be a whole number from {minimum} to {MAX_NUMBER}."
    return value, None


def _goal(name: str, *, lock: bool = False) -> UserGoal | None:
    """With `lock`, the row stays locked until commit, so a read-modify-write
    can't interleave with another request's and lose its update."""
    if lock:
        return db.session.get(UserGoal, (current_user.id, name), with_for_update=True, populate_existing=True)
    return db.session.get(UserGoal, (current_user.id, name))


def _not_found(name: str):
    return jsonify(error=f"No goal named {name!r}."), 404


def _all_goals() -> list[UserGoal]:
    return db.session.scalars(
        select(UserGoal).where(UserGoal.user_id == current_user.id).order_by(UserGoal.goal_name)).all()


def _goals_response(goals: list[UserGoal], today: date):
    return jsonify(goals=[g.to_dict(today) for g in goals], date=today.isoformat())


@bp.get("")
def list_goals():
    return _goals_response(_all_goals(), _today())


@bp.put("/<name>")
def set_goal(name: str):
    name = name.strip()
    if not name or len(name) > MAX_NAME_CHARS:
        return jsonify(error=f"Goal names must be 1 to {MAX_NAME_CHARS} characters."), 400
    value, error = _number(request.get_json(silent=True), "value", minimum=1)
    if error:
        return jsonify(error=error), 400

    goal = _goal(name)
    created = goal is None
    if created:
        goal = UserGoal(user_id=current_user.id, goal_name=name, goal_progress=0)
        db.session.add(goal)
    goal.goal_value = value
    try:
        db.session.commit()
    except IntegrityError:
        # A simultaneous request created it between our check and here; update that one.
        db.session.rollback()
        goal, created = _goal(name), False
        goal.goal_value = value
        db.session.commit()
    return jsonify(goal.to_dict(_today())), 201 if created else 200


@bp.delete("/<name>")
def delete_goal(name: str):
    goal = _goal(name.strip())
    if goal is None:
        return _not_found(name)
    db.session.delete(goal)
    db.session.commit()
    return "", 204


@bp.post("/<name>/progress")
def add_progress(name: str):
    amount, error = _number(request.get_json(silent=True), "amount", minimum=-MAX_NUMBER)
    if error:
        return jsonify(error=error), 400
    goal = _goal(name.strip(), lock=True)
    if goal is None:
        return _not_found(name)

    today = _today()
    goal.add_progress(amount, today)
    db.session.commit()
    return jsonify(goal.to_dict(today))


@bp.put("/<name>/progress")
def set_progress(name: str):
    goal = _goal(name.strip())
    if goal is None:
        return _not_found(name)
    progress, error = _number(request.get_json(silent=True), "progress", minimum=0)
    if error:
        return jsonify(error=error), 400

    today = _today()
    goal.set_progress(progress, today)
    db.session.commit()
    return jsonify(goal.to_dict(today))


@bp.post("/reset")
def reset_progress():
    """The tracker's "Reset day" button. Midnight resets on its own; this is for
    starting over partway through a day."""
    today = _today()
    goals = _all_goals()
    for goal in goals:
        goal.set_progress(0, today)
    db.session.commit()
    return _goals_response(goals, today)
