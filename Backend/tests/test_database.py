"""Database tests: schema, pgvector search, ingredient arrays, recipe books,
constraints, and cascading deletes.

Needs the Postgres container (`docker compose up -d`); skips without it.
See conftest.py for how the test database is built.
"""

from __future__ import annotations

import time
from datetime import date, timedelta

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import func, select, text
from sqlalchemy.exc import DataError, IntegrityError, StatementError

from app.extensions import db
from app.models.recipe import Recipe, RecipeEmbedding, RecipeMetadata
from app.models.user import RecipeBook, RecipeBookFolder, User, UserGoal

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


def test_every_reference_to_recipes_users_and_folders_cascades():
    """Every foreign key to recipes, users or folders must be ON DELETE CASCADE, or
    deleting one fails while rows still point at it. Use the helpers in
    app/models/foreign_keys.py.
    Reads the models only, so it runs without the database."""
    missing = [
        f"{fk.parent.table.name}.{fk.parent.name} -> {fk.column.table.name}"
        for table in db.metadata.tables.values()
        for fk in table.foreign_keys
        if fk.column.table.name in ("recipes", "users", "recipe_book_folders") and fk.ondelete != "CASCADE"
    ]
    assert missing == []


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


def test_recipe_book_rejects_missing_user(session):
    recipe = add_recipe(session, "Soup", one_hot(0), ["onion"])
    session.add(RecipeBook(user_id=999, recipe_id=recipe.id))
    with pytest.raises(IntegrityError):
        session.flush()


# --- constraints ---

@pytest.mark.parametrize("field", ["username", "email"])
def test_user_fields_are_unique(session, field):
    add_user(session, "cook")
    clash = User(username="other", email="other@example.com", password_hash="x")
    setattr(clash, field, {"username": "cook", "email": "cook@example.com"}[field])
    session.add(clash)
    with pytest.raises(IntegrityError):
        session.flush()


@pytest.mark.parametrize("field", ["title", "ingredients", "directions"])
def test_recipe_text_fields_are_required(session, field):
    recipe = Recipe(title="t", ingredients="i", directions="d")
    setattr(recipe, field, None)
    session.add(recipe)
    with pytest.raises(IntegrityError):
        session.flush()


@pytest.mark.parametrize("model, values", [
    (RecipeEmbedding, {"embedding": one_hot(0)}),
    (RecipeMetadata, {"canonical_ingredients": ["onion"]}),
])
def test_recipe_children_reject_missing_recipe(session, model, values):
    session.add(model(recipe_id=999, **values))
    with pytest.raises(IntegrityError):
        session.flush()


def test_recipe_has_at_most_one_embedding(session):
    recipe = add_recipe(session, "Soup", one_hot(0), ["onion"])
    session.expunge_all()  # otherwise the session itself refuses the duplicate key
    session.add(RecipeEmbedding(recipe_id=recipe.id, embedding=one_hot(1)))
    with pytest.raises(IntegrityError):
        session.flush()


# --- update and delete ---

def count(session, model) -> int:
    return session.scalar(select(func.count()).select_from(model))


def test_recipe_update_persists(session):
    recipe = add_recipe(session, "Soup", one_hot(0), ["onion"])
    recipe.title = "Stew"
    session.flush()
    session.expire_all()
    assert db.session.get(Recipe, recipe.id).title == "Stew"


def test_deleting_recipe_deletes_its_embedding_metadata_and_book_entries(session):
    user = add_user(session, "cook")
    recipe = add_recipe(session, "Soup", one_hot(0), ["onion"])
    other = add_recipe(session, "Salad", one_hot(1), ["lettuce"])
    session.add_all([RecipeBook(user_id=user.id, recipe_id=recipe.id),
                     RecipeBook(user_id=user.id, recipe_id=other.id)])
    session.flush()

    session.execute(Recipe.__table__.delete().where(Recipe.id == recipe.id))
    session.expire_all()

    for model in (RecipeEmbedding, RecipeMetadata, RecipeBook):
        assert session.scalars(select(model.recipe_id)).all() == [other.id]
    assert db.session.get(User, user.id) is not None  # the user stays


def test_deleting_user_deletes_their_book_entries_but_not_recipes(session):
    cook = add_user(session, "cook")
    other = add_user(session, "other")
    recipe = add_recipe(session, "Soup", one_hot(0), ["onion"])
    session.add_all([RecipeBook(user_id=cook.id, recipe_id=recipe.id),
                     RecipeBook(user_id=other.id, recipe_id=recipe.id)])
    session.flush()

    session.execute(User.__table__.delete().where(User.id == cook.id))
    session.expire_all()

    assert session.scalars(select(RecipeBook.user_id)).all() == [other.id]
    assert count(session, Recipe) == 1


def test_removing_book_entry_keeps_user_and_recipe(session):
    user = add_user(session, "cook")
    recipe = add_recipe(session, "Soup", one_hot(0), ["onion"])
    entry = RecipeBook(user_id=user.id, recipe_id=recipe.id)
    session.add(entry)
    session.flush()

    session.delete(entry)
    session.flush()

    assert count(session, RecipeBook) == 0
    assert count(session, User) == 1
    assert count(session, Recipe) == 1


def test_deleting_user_deletes_recipes_they_own(session):
    owner = add_user(session, "owner")
    owned = add_recipe(session, "Mine", one_hot(0), ["onion"])
    shared = add_recipe(session, "Shared", one_hot(1), ["garlic"])
    owned.owner_id = owner.id
    session.flush()

    session.execute(User.__table__.delete().where(User.id == owner.id))
    session.expire_all()

    assert session.scalars(select(Recipe.id)).all() == [shared.id]
    assert session.scalars(select(RecipeEmbedding.recipe_id)).all() == [shared.id]


# --- recipe book folders ---

def add_folder(session, user: User, name: str, parent: RecipeBookFolder | None = None) -> RecipeBookFolder:
    folder = RecipeBookFolder(user_id=user.id, name=name, parent_id=parent.id if parent else None)
    session.add(folder)
    session.flush()
    return folder


def test_recipe_can_be_saved_in_several_folders(session):
    user = add_user(session, "cook")
    recipe = add_recipe(session, "Soup", one_hot(0), ["onion"])
    winter, quick = add_folder(session, user, "Winter"), add_folder(session, user, "Quick")
    session.add_all([RecipeBook(user_id=user.id, recipe_id=recipe.id, folder_id=winter.id),
                     RecipeBook(user_id=user.id, recipe_id=recipe.id, folder_id=quick.id),
                     RecipeBook(user_id=user.id, recipe_id=recipe.id)])  # and unfiled
    session.flush()
    assert count(session, RecipeBook) == 3


def test_recipe_cannot_be_saved_twice_in_one_folder(session):
    user = add_user(session, "cook")
    recipe = add_recipe(session, "Soup", one_hot(0), ["onion"])
    folder = add_folder(session, user, "Winter")
    session.add(RecipeBook(user_id=user.id, recipe_id=recipe.id, folder_id=folder.id))
    session.flush()
    session.add(RecipeBook(user_id=user.id, recipe_id=recipe.id, folder_id=folder.id))
    with pytest.raises(IntegrityError):
        session.flush()


def test_recipe_book_rejects_missing_folder(session):
    user = add_user(session, "cook")
    recipe = add_recipe(session, "Soup", one_hot(0), ["onion"])
    session.add(RecipeBook(user_id=user.id, recipe_id=recipe.id, folder_id=999))
    with pytest.raises(IntegrityError):
        session.flush()


@pytest.mark.parametrize("nested", [False, True])
def test_sibling_folder_names_are_unique(session, nested):
    user = add_user(session, "cook")
    parent = add_folder(session, user, "Desserts") if nested else None
    add_folder(session, user, "Cakes", parent)
    session.add(RecipeBookFolder(user_id=user.id, name="Cakes", parent_id=parent.id if parent else None))
    with pytest.raises(IntegrityError):
        session.flush()


def test_same_folder_name_allowed_in_other_places(session):
    cook, other = add_user(session, "cook"), add_user(session, "other")
    desserts = add_folder(session, cook, "Desserts")
    add_folder(session, cook, "Cakes")
    add_folder(session, cook, "Cakes", desserts)  # different parent
    add_folder(session, other, "Cakes")           # different user
    assert count(session, RecipeBookFolder) == 4


def test_deleting_folder_deletes_subfolders_and_their_entries(session):
    user = add_user(session, "cook")
    recipe = add_recipe(session, "Cake", one_hot(0), ["flour"])
    desserts = add_folder(session, user, "Desserts")
    cakes = add_folder(session, user, "Cakes", desserts)
    quick = add_folder(session, user, "Quick")
    session.add_all([RecipeBook(user_id=user.id, recipe_id=recipe.id, folder_id=cakes.id),
                     RecipeBook(user_id=user.id, recipe_id=recipe.id, folder_id=quick.id)])
    session.flush()

    session.execute(RecipeBookFolder.__table__.delete().where(RecipeBookFolder.id == desserts.id))
    session.expire_all()

    assert session.scalars(select(RecipeBookFolder.id)).all() == [quick.id]
    assert session.scalars(select(RecipeBook.folder_id)).all() == [quick.id]
    assert count(session, Recipe) == 1


def test_deleting_user_deletes_their_folders(session):
    cook, other = add_user(session, "cook"), add_user(session, "other")
    add_folder(session, cook, "Mine")
    theirs = add_folder(session, other, "Theirs")
    session.execute(User.__table__.delete().where(User.id == cook.id))
    session.expire_all()
    assert session.scalars(select(RecipeBookFolder.id)).all() == [theirs.id]


# --- goals ---

TODAY = date(2026, 10, 19)


def test_goal_progress_reads_zero_on_a_later_day():
    goal = UserGoal(goal_name="calories", goal_value=2000, goal_progress=0)
    goal.add_progress(500, TODAY)
    goal.add_progress(300, TODAY)
    assert goal.progress_on(TODAY) == 800
    assert goal.progress_on(TODAY + timedelta(days=1)) == 0


def test_goal_progress_restarts_from_zero_on_a_new_day():
    goal = UserGoal(goal_name="calories", goal_value=2000, goal_progress=0)
    goal.add_progress(500, TODAY)
    goal.add_progress(200, TODAY + timedelta(days=1))
    assert goal.progress_on(TODAY + timedelta(days=1)) == 200


def test_goal_progress_never_goes_below_zero():
    goal = UserGoal(goal_name="calories", goal_value=2000, goal_progress=0)
    goal.add_progress(100, TODAY)
    goal.add_progress(-500, TODAY)
    assert goal.progress_on(TODAY) == 0


def test_goal_names_are_unique_per_user(session):
    cook, other = add_user(session, "cook"), add_user(session, "other")
    session.add_all([UserGoal(user_id=cook.id, goal_name="calories", goal_value=2000),
                     UserGoal(user_id=other.id, goal_name="calories", goal_value=1800)])
    session.flush()
    session.expunge_all()  # otherwise the session itself refuses the duplicate key
    session.add(UserGoal(user_id=cook.id, goal_name="calories", goal_value=2500))
    with pytest.raises(IntegrityError):
        session.flush()


@pytest.mark.parametrize("values", [{"goal_value": 0}, {"goal_value": -1}, {"goal_progress": -1}])
def test_goal_check_constraints(session, values):
    user = add_user(session, "cook")
    session.add(UserGoal(user_id=user.id, goal_name="calories", **{"goal_value": 2000, **values}))
    with pytest.raises(IntegrityError):
        session.flush()


def test_deleting_user_deletes_their_goals(session):
    user = add_user(session, "cook")
    session.add(UserGoal(user_id=user.id, goal_name="calories", goal_value=2000))
    session.flush()
    session.execute(User.__table__.delete())
    session.expire_all()
    assert count(session, UserGoal) == 0
