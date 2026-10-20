"""Tests for registration and login in app/routes/auth.py.

Needs the Postgres container (`docker compose up -d`); skips without it.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.extensions import db
from app.models.user import User
from conftest import PASSWORD

pytestmark = pytest.mark.db

ALICE = {"username": "alice", "email": "alice@example.com", "password": PASSWORD}


def register(client, **overrides):
    return client.post("/api/auth/register", json={**ALICE, **overrides})


def me(client):
    return client.get("/api/auth/me")


# --- register ---

def test_register_creates_user_and_logs_in(client):
    resp = register(client)
    assert resp.status_code == 201
    body = resp.get_json()
    assert body["username"] == "alice"
    assert body["email"] == "alice@example.com"
    assert "password_hash" not in body
    assert me(client).get_json()["id"] == body["id"]


def test_password_is_stored_hashed(client):
    register(client)
    stored = db.session.scalar(select(User.password_hash))
    assert PASSWORD not in stored
    assert stored.startswith("scrypt:")


def test_register_normalizes_email(client):
    body = register(client, username=" alice ", email=" Alice@Example.COM ").get_json()
    assert body["username"] == "alice"
    assert body["email"] == "alice@example.com"


@pytest.mark.parametrize("field, value", [("username", "alice"), ("email", "ALICE@example.com")])
def test_register_rejects_taken_username_or_email(client, app, field, value):
    register(client)
    resp = register(app.test_client(), **{"username": "bob", "email": "bob@example.com", field: value})
    assert resp.status_code == 409


def test_usernames_differing_only_in_case_are_taken(client, app):
    register(client)
    resp = register(app.test_client(), username="Alice", email="other@example.com")
    assert resp.status_code == 409


def test_login_ignores_username_case(client, app):
    register(app.test_client(), username="Alice")
    resp = client.post("/api/auth/login", json={"username": "aLICE", "password": PASSWORD})
    assert resp.status_code == 200
    assert resp.get_json()["username"] == "Alice"  # keeps the case it was registered with


@pytest.mark.parametrize("overrides", [
    {"username": ""},
    {"username": "x" * 81},
    {"email": "not-an-email"},
    {"email": "a@localhost"},
    {"password": "short"},
    {"password": "x" * 257},
    {"password": None},
])
def test_register_rejects_invalid_fields(client, overrides):
    resp = register(client, **overrides)
    assert resp.status_code == 400
    assert "error" in resp.get_json()


def test_register_rejects_non_object_body(client):
    assert client.post("/api/auth/register", json=["alice"]).status_code == 400


# --- login / logout / me ---

def test_login_with_correct_password(client, app):
    register(app.test_client())
    resp = client.post("/api/auth/login", json={"username": "alice", "password": PASSWORD})
    assert resp.status_code == 200
    assert me(client).get_json()["username"] == "alice"


@pytest.mark.parametrize("username, password", [("alice", "wrong password"), ("nobody", PASSWORD)])
def test_login_failure_is_401_with_same_message(client, app, username, password):
    register(app.test_client())
    resp = client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 401
    assert resp.get_json() == {"error": "Wrong username or password."}  # doesn't say which was wrong
    assert me(client).status_code == 401


def test_login_rejects_overlong_password(client, app):
    register(app.test_client())
    resp = client.post("/api/auth/login", json={"username": "alice", "password": "x" * 257})
    assert resp.status_code == 401
    assert resp.get_json() == {"error": "Wrong username or password."}


@pytest.mark.parametrize("payload", [{}, {"username": "alice"}, ["alice"]])
def test_login_rejects_malformed_body(client, payload):
    assert client.post("/api/auth/login", json=payload).status_code == 400


def test_logout_ends_session(client):
    register(client)
    assert client.post("/api/auth/logout").status_code == 204
    assert me(client).status_code == 401


def test_logout_when_logged_out_is_harmless(client):
    assert client.post("/api/auth/logout").status_code == 204


def test_me_logged_out_is_401_json(client):
    resp = me(client)
    assert resp.status_code == 401
    assert resp.get_json() == {"error": "Log in first."}


# --- the session cookie ---

def test_session_cookie_is_httponly_and_lax(client):
    cookie = register(client).headers["Set-Cookie"]
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie


def test_forged_session_cookie_is_ignored(client, app):
    """Someone who edits the cookie (e.g. to another user's id) breaks the
    signature, so they're treated as logged out."""
    register(client)
    forged = app.test_client()
    forged.set_cookie("session", client.get_cookie("session").value + "x")
    assert me(forged).status_code == 401


def test_deleted_user_is_logged_out(client):
    register(client)
    db.session.execute(User.__table__.delete())
    db.session.commit()
    assert me(client).status_code == 401
