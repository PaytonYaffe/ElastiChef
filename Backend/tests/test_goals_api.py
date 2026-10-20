"""Tests for the daily goal endpoints in app/routes/goals.py.

`today` is a fixture that pins the date the API sees, and `today.advance()`
moves it to the next day, so midnight can be tested without waiting for it.

Needs the Postgres container (`docker compose up -d`); skips without it.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

import app.routes.goals as goals_module

pytestmark = pytest.mark.db

DAY_ONE = date(2026, 10, 19)


class _Clock:
    def __init__(self):
        self.day = DAY_ONE

    def advance(self, days: int = 1):
        self.day += timedelta(days=days)


@pytest.fixture
def today(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(goals_module, "_today", lambda: clock.day)
    return clock


@pytest.fixture
def cook(make_client, today):
    return make_client("cook")


def set_goal(client, name="calories", value=2000):
    return client.put(f"/api/goals/{name}", json={"value": value})


def add(client, amount, name="calories"):
    return client.post(f"/api/goals/{name}/progress", json={"amount": amount})


def goals(client) -> dict:
    return {g["name"]: g for g in client.get("/api/goals").get_json()["goals"]}


# --- login ---

@pytest.mark.parametrize("method, path", [
    ("get", "/api/goals"),
    ("put", "/api/goals/calories"),
    ("delete", "/api/goals/calories"),
    ("post", "/api/goals/calories/progress"),
    ("put", "/api/goals/calories/progress"),
    ("post", "/api/goals/reset"),
])
def test_every_route_requires_login(client, method, path):
    resp = getattr(client, method)(path, json={"value": 1, "amount": 1, "progress": 1})
    assert resp.status_code == 401


def test_users_only_see_their_own_goals(cook, make_client):
    other = make_client("other")
    set_goal(cook, "calories", 2000)
    set_goal(other, "protein", 120)
    assert list(goals(cook)) == ["calories"]
    assert list(goals(other)) == ["protein"]


def test_users_cannot_change_each_others_goals(cook, make_client):
    other = make_client("other")
    set_goal(cook, "calories", 2000)
    assert add(other, 500).status_code == 404
    assert other.delete("/api/goals/calories").status_code == 404
    set_goal(other, "calories", 1500)  # creates other's own goal, leaves cook's alone
    assert goals(cook)["calories"]["value"] == 2000


# --- getting and setting goals ---

def test_list_starts_empty(cook):
    assert cook.get("/api/goals").get_json() == {"goals": [], "date": "2026-10-19"}


def test_create_then_update_goal(cook):
    resp = set_goal(cook, "calories", 2000)
    assert resp.status_code == 201
    assert resp.get_json() == {"name": "calories", "value": 2000, "progress": 0, "date": "2026-10-19"}

    resp = set_goal(cook, "calories", 2500)
    assert resp.status_code == 200
    assert goals(cook)["calories"]["value"] == 2500


def test_changing_target_keeps_progress(cook):
    set_goal(cook)
    add(cook, 500)
    set_goal(cook, value=2500)
    assert goals(cook)["calories"]["progress"] == 500


def test_list_is_sorted_by_name(cook):
    for name in ("water", "calories", "protein"):
        set_goal(cook, name, 10)
    assert list(goals(cook)) == ["calories", "protein", "water"]


@pytest.mark.parametrize("body", [
    {}, {"value": 0}, {"value": -5}, {"value": 1.5}, {"value": "2000"}, {"value": True},
    {"value": 1_000_001}, ["value"],
])
def test_set_goal_rejects_invalid_value(cook, body):
    assert cook.put("/api/goals/calories", json=body).status_code == 400
    assert goals(cook) == {}


def test_set_goal_rejects_overlong_name(cook):
    assert set_goal(cook, "x" * 513).status_code == 400


def test_delete_goal(cook):
    set_goal(cook)
    assert cook.delete("/api/goals/calories").status_code == 204
    assert goals(cook) == {}
    assert cook.delete("/api/goals/calories").status_code == 404


# --- progress ---

def test_logging_adds_up(cook):
    set_goal(cook)
    add(cook, 500)
    resp = add(cook, 300)
    assert resp.status_code == 200
    assert resp.get_json()["progress"] == 800


def test_negative_amount_undoes_but_stops_at_zero(cook):
    set_goal(cook)
    add(cook, 500)
    assert add(cook, -200).get_json()["progress"] == 300
    assert add(cook, -1000).get_json()["progress"] == 0


def test_progress_can_exceed_target(cook):
    set_goal(cook, value=100)
    assert add(cook, 150).get_json()["progress"] == 150


def test_set_progress_directly(cook):
    set_goal(cook)
    add(cook, 500)
    resp = cook.put("/api/goals/calories/progress", json={"progress": 1200})
    assert resp.get_json()["progress"] == 1200


@pytest.mark.parametrize("body", [{}, {"amount": 1.5}, {"amount": "5"}, {"amount": False}, ["amount"]])
def test_add_progress_rejects_invalid_amount(cook, body):
    set_goal(cook)
    assert cook.post("/api/goals/calories/progress", json=body).status_code == 400


def test_set_progress_rejects_negative(cook):
    set_goal(cook)
    assert cook.put("/api/goals/calories/progress", json={"progress": -1}).status_code == 400


def test_progress_on_missing_goal_is_404(cook):
    assert add(cook, 100).status_code == 404
    assert cook.put("/api/goals/calories/progress", json={"progress": 1}).status_code == 404


def test_reset_zeroes_every_goal_today(cook):
    set_goal(cook, "calories", 2000)
    set_goal(cook, "protein", 120)
    add(cook, 500, "calories")
    add(cook, 40, "protein")
    resp = cook.post("/api/goals/reset")
    assert resp.status_code == 200
    assert [g["progress"] for g in resp.get_json()["goals"]] == [0, 0]
    assert add(cook, 100, "calories").get_json()["progress"] == 100


# --- midnight ---

def test_progress_resets_at_midnight(cook, today):
    set_goal(cook)
    add(cook, 1800)
    today.advance()
    listed = cook.get("/api/goals").get_json()
    assert listed["date"] == "2026-10-20"
    assert listed["goals"][0]["progress"] == 0
    assert listed["goals"][0]["value"] == 2000  # the target stays


def test_first_log_of_a_new_day_starts_from_zero(cook, today):
    set_goal(cook)
    add(cook, 1800)
    today.advance()
    assert add(cook, 300).get_json()["progress"] == 300


def test_progress_reset_survives_skipped_days(cook, today):
    set_goal(cook)
    add(cook, 1800)
    today.advance(days=5)  # nobody logged in for days; nothing had to run in between
    assert goals(cook)["calories"]["progress"] == 0


def test_today_uses_goal_timezone(app, monkeypatch):
    """At 02:00 UTC it's still the previous evening in Chicago."""
    moment = datetime(2026, 10, 20, 2, 0, tzinfo=timezone.utc)

    class FakeDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment.astimezone(tz)

    monkeypatch.setattr(goals_module, "datetime", FakeDatetime)
    monkeypatch.setitem(app.config, "GOAL_TIMEZONE", "America/Chicago")
    assert goals_module._today() == date(2026, 10, 19)
    monkeypatch.setitem(app.config, "GOAL_TIMEZONE", "UTC")
    assert goals_module._today() == date(2026, 10, 20)
    assert ZoneInfo("America/Chicago")  # tzdata is installed (Windows has no built-in zone data)
