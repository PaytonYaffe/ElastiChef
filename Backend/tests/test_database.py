"""Database tests: schema, pgvector search, ingredient arrays, and recipe books.

Needs the Postgres container (`docker compose up -d`); skips without it.
See conftest.py for how the test database is built.
"""

from __future__ import annotations

import time

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import text
from sqlalchemy.exc import DataError, IntegrityError, StatementError

from app.extensions import db
from app.models.recipe import Recipe, RecipeEmbedding, RecipeMetadata
from app.models.user import RecipeBook, User

pytestmark = pytest.mark.db

DIM = 384


def one_hot(i: int) -> list[float]:
    """A unit vector along axis i, so distances between test vectors are known exactly."""
    v = [0.0] * DIM
    v[i] = 1.0
    return v


def add_recipe(session, title: str, vec: list[float], ingredients: list[str]) -> Recipe:
    recipe = Recipe(title=title, ingredients="x", directions="y")
    session.add(recipe)
    session.flush()
    session.add_all([
        RecipeEmbedding(recipe_id=recipe.id, embedding=vec),
        RecipeMetadata(recipe_id=recipe.id, canonical_ingredients=ingredients),
    ])
    session.flush()
    return recipe


def add_user(session, name: str) -> User:
    user = User(username=name, email=f"{name}@example.com", password_hash="x")
    session.add(user)
    session.flush()
    return user


# --- schema ---

def test_models_match_migrations(session):
    """Fails when a model changes without a migration, or a migration has
    something the models don't declare (which `flask db migrate` would then drop)."""
    context = MigrationContext.configure(session.connection(), opts={"compare_type": True})
    assert compare_metadata(context, db.metadata) == []


def test_indexes_exist(session):
    rows = session.execute(text(
        "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'")).all()
    defs = {name: definition for name, definition in rows}
    assert "USING hnsw (embedding vector_cosine_ops)" in defs["ix_recipe_embeddings_embedding"]
    assert "USING gin (canonical_ingredients)" in defs["ix_recipe_metadata_canonical_ingredients"]


# --- vector search ---

def test_nearest_neighbor_returns_closest_recipe(session):
    near = add_recipe(session, "Near", one_hot(0), ["onion"])
    add_recipe(session, "Far", one_hot(1), ["garlic"])
    nearest = RecipeEmbedding.query.order_by(
        RecipeEmbedding.embedding.cosine_distance(one_hot(0))).first()
    assert nearest.recipe_id == near.id


def test_embedding_round_trips(session):
    vec = [i / DIM for i in range(DIM)]
    recipe = add_recipe(session, "Round trip", vec, ["salt"])
    session.expire_all()  # force a real read from the database
    stored = db.session.get(RecipeEmbedding, recipe.id).embedding
    assert len(stored) == DIM
    assert stored[1] == pytest.approx(vec[1], rel=1e-6)


def test_wrong_dimension_is_rejected(session):
    with pytest.raises((StatementError, DataError)):
        add_recipe(session, "Bad", [0.1, 0.2, 0.3], ["onion"])


# --- ingredient arrays ---

def test_contains_matches_recipes_with_all_ingredients(session):
    both = add_recipe(session, "Both", one_hot(0), ["onion", "garlic"])
    add_recipe(session, "Onion only", one_hot(1), ["onion"])
    hits = RecipeMetadata.query.filter(
        RecipeMetadata.canonical_ingredients.contains(["onion", "garlic"])).all()
    assert [m.recipe_id for m in hits] == [both.id]


def test_overlap_matches_recipes_with_any_ingredient(session):
    a = add_recipe(session, "A", one_hot(0), ["onion"])
    b = add_recipe(session, "B", one_hot(1), ["garlic"])
    add_recipe(session, "C", one_hot(2), ["sugar"])
    hits = RecipeMetadata.query.filter(
        RecipeMetadata.canonical_ingredients.overlap(["onion", "garlic"])).all()
    assert sorted(m.recipe_id for m in hits) == sorted([a.id, b.id])


def test_ingredient_filter_combines_with_vector_ranking(session):
    """The intended "what can I make" query: filter by ingredients, rank by similarity."""
    best = add_recipe(session, "Best", one_hot(0), ["onion", "garlic"])
    add_recipe(session, "Closer but no garlic", one_hot(0), ["onion"])
    worse = add_recipe(session, "Worse", one_hot(1), ["onion", "garlic"])
    rows = (
        db.session.query(RecipeEmbedding.recipe_id)
        .join(RecipeMetadata, RecipeMetadata.recipe_id == RecipeEmbedding.recipe_id)
        .filter(RecipeMetadata.canonical_ingredients.contains(["onion", "garlic"]))
        .order_by(RecipeEmbedding.embedding.cosine_distance(one_hot(0)))
        .all()
    )
    assert [r.recipe_id for r in rows] == [best.id, worse.id]


# --- users and recipe books ---

def test_timestamps_are_set_per_row(session):
    first = add_user(session, "first")
    time.sleep(0.01)
    second = add_user(session, "second")
    assert first.created_at is not None
    assert second.created_at > first.created_at  # a fixed default would make these equal


def test_recipe_book_links_user_and_recipe(session):
    user = add_user(session, "cook")
    recipe = add_recipe(session, "Soup", one_hot(0), ["onion"])
    session.add(RecipeBook(user_id=user.id, recipe_id=recipe.id))
    session.flush()
    entry = RecipeBook.query.filter_by(user_id=user.id).one()
    assert entry.recipe_id == recipe.id
    assert entry.added_at is not None


def test_recipe_book_rejects_duplicates(session):
    user = add_user(session, "cook")
    recipe = add_recipe(session, "Soup", one_hot(0), ["onion"])
    session.add(RecipeBook(user_id=user.id, recipe_id=recipe.id))
    session.flush()
    session.add(RecipeBook(user_id=user.id, recipe_id=recipe.id))
    with pytest.raises(IntegrityError):
        session.flush()


def test_recipe_book_rejects_missing_recipe(session):
    user = add_user(session, "cook")
    session.add(RecipeBook(user_id=user.id, recipe_id=999))
    with pytest.raises(IntegrityError):
        session.flush()
