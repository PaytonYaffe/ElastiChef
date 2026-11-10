"""Shared fixtures for tests that need the Postgres database.

Tests run against a separate database (`elastichef_test` by default, override
with TEST_DATABASE_URL) that is wiped and rebuilt from the migrations at the
start of every run, so the migrations themselves are exercised too. It lives
in the same Docker container as the dev database; start it with
`docker compose up -d`. Without it, database tests skip instead of failing.
"""

import os

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL", "postgresql+psycopg2://user:pass@localhost:5432/elastichef_test")
# must be set before `config` is imported; load_dotenv won't override an existing variable
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ.setdefault("SECRET_KEY", "test-secret-key")

import pytest
from flask import g
from flask.testing import FlaskClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError


def _ensure_test_database(url):
    """Create the test database if it doesn't exist yet."""
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            exists = conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": url.database}
            ).scalar()
            if not exists:
                conn.execute(text(f'CREATE DATABASE "{url.database}"'))
    finally:
        admin.dispose()


PASSWORD = "correct horse battery"


class _TestClient(FlaskClient):
    """The `app` fixture keeps one app context open for the whole run, and Flask
    reuses it for every request instead of starting a fresh one. Flask-Login
    caches the logged-in user on `g` in that context, so without this, one
    client's user would carry over into the next client's requests."""

    def open(self, *args, **kwargs):
        g.pop("_login_user", None)
        return super().open(*args, **kwargs)


@pytest.fixture(scope="session")
def app():
    url = make_url(TEST_DATABASE_URL)
    if not url.database.endswith("_test"):
        # the schema is dropped below; never let that hit a real database
        pytest.exit(f"Refusing to run: test database {url.database!r} must end in '_test'.")
    try:
        _ensure_test_database(url)
    except OperationalError as exc:
        pytest.skip(f"database unavailable (start it with `docker compose up -d`): {exc.orig}")

    from flask_migrate import upgrade
    from app import create_app
    from app.extensions import db

    app = create_app()
    app.test_client_class = _TestClient
    with app.app_context():
        # start from an empty schema and build it with the real migrations
        db.session.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
        db.session.commit()
        upgrade()
        yield app
        db.session.remove()


@pytest.fixture
def session(app):
    """The app's db.session, emptied after each test so tests don't see each other's rows."""
    from app.extensions import db

    yield db.session
    db.session.rollback()
    db.session.execute(text(
        "TRUNCATE recipe_books, recipe_book_folders, user_goals, "
        "user_ingredient_preferences, ingredient_nutrients, canonical_ingredients, "
        "recipe_embeddings, recipe_metadata, recipes, users "
        "RESTART IDENTITY CASCADE"))
    db.session.commit()


@pytest.fixture
def client(app, session):
    """Flask's test client, for calling the API without a server. Logged out.
    Depends on `session` so rows the endpoints commit are still wiped after each test."""
    return app.test_client()


@pytest.fixture
def make_client(app, session):
    """Returns `make(username)`: registers that user through the API and gives
    back a client logged in as them, with their id as `.user_id`."""

    def make(username: str = "cook") -> FlaskClient:
        c = app.test_client()
        resp = c.post("/api/auth/register", json={
            "username": username, "email": f"{username}@example.com", "password": PASSWORD})
        assert resp.status_code == 201, resp.get_json()
        c.user_id = resp.get_json()["id"]
        return c

    return make
