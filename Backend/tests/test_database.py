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
from sqlalchemy import any_, func, select, text
from sqlalchemy.exc import DataError, IntegrityError, StatementError

from app.extensions import db
from app.models.nutrition import NUTRIENT_COLUMNS, CanonicalIngredient, IngredientNutrient
from app.models.recipe import Recipe, RecipeEmbedding, RecipeMetadata
from app.models.user import RecipeBook, RecipeBookFolder, User, UserGoal, UserIngredientPreference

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


# --- canonical ingredients and their USDA nutrients ---

BUTTER = dict(fdc_id=173410, fdc_description="Butter, salted", data_type="SR Legacy", match_score=0.78,
              energy_kcal=717.0, protein_g=0.85, fat_g=81.11, carbs_g=0.06, fiber_g=0.0, sugars_g=0.06,
              sodium_mg=643.0, saturated_fat_g=51.368, cholesterol_mg=215.0,
              portions=[{"amount": 1.0, "unit": "cup", "grams": 227.0},
                        {"amount": 1.0, "unit": "tbsp", "grams": 14.2}])


def add_ingredient(session, name: str, recipe_count: int = 100, **nutrients) -> CanonicalIngredient:
    """A canonical ingredient; with nutrient values, also its ingredient_nutrients row."""
    ingredient = CanonicalIngredient(name=name, recipe_count=recipe_count)
    session.add(ingredient)
    session.flush()
    if nutrients:
        values = {"fdc_id": 1, "fdc_description": name, "data_type": "SR Legacy", **nutrients}
        session.add(IngredientNutrient(canonical_ingredient=name, **values))
        session.flush()
    return ingredient


def test_ingredient_nutrients_round_trip(session):
    add_ingredient(session, "butter", 502749, **BUTTER)
    session.expire_all()  # force a real read from the database

    row = db.session.get(IngredientNutrient, "butter")
    assert row.fdc_description == "Butter, salted"
    assert row.nutrition() == {column: BUTTER[column] for column in NUTRIENT_COLUMNS}
    assert row.portions == BUTTER["portions"]
    assert row.updated_at is not None
    assert db.session.get(CanonicalIngredient, "butter").recipe_count == 502749


def test_one_nutrient_is_one_column_read(session):
    """The point of typed columns: a single value comes back by primary key."""
    add_ingredient(session, "butter", **BUTTER)
    protein = session.scalar(select(IngredientNutrient.protein_g).where(
        IngredientNutrient.canonical_ingredient == "butter"))
    assert protein == 0.85


def test_grams_for_converts_household_units(session):
    add_ingredient(session, "butter", **BUTTER)
    butter = db.session.get(IngredientNutrient, "butter")
    assert butter.grams_for("cup") == 227.0
    assert butter.grams_for("Tbsp", 2) == pytest.approx(28.4)
    assert butter.grams_for("stick") is None  # not a unit USDA lists here


def test_unknown_nutrients_stay_null_and_portions_default_to_empty(session):
    add_ingredient(session, "saffron", energy_kcal=310.0)
    session.expire_all()
    row = db.session.get(IngredientNutrient, "saffron")
    assert row.energy_kcal == 310.0
    assert row.fiber_g is None  # unknown, which is not the same as 0
    assert row.portions == []
    assert row.match_score is None


def test_ingredient_nutrients_update_persists(session):
    add_ingredient(session, "butter", **BUTTER)
    row = db.session.get(IngredientNutrient, "butter")
    row.fdc_description, row.energy_kcal = "Butter, without salt", 717.5
    row.portions = [{"amount": 1.0, "unit": "stick", "grams": 113.0}]
    session.flush()
    session.expire_all()
    row = db.session.get(IngredientNutrient, "butter")
    assert (row.fdc_description, row.energy_kcal) == ("Butter, without salt", 717.5)
    assert row.grams_for("stick") == 113.0


def test_removing_nutrients_keeps_the_ingredient(session):
    add_ingredient(session, "butter", **BUTTER)
    session.delete(db.session.get(IngredientNutrient, "butter"))
    session.flush()
    assert count(session, IngredientNutrient) == 0
    assert count(session, CanonicalIngredient) == 1


def test_nutrients_need_a_canonical_ingredient(session):
    session.add(IngredientNutrient(canonical_ingredient="unicorn", fdc_id=1,
                                   fdc_description="x", data_type="SR Legacy"))
    with pytest.raises(IntegrityError):
        session.flush()


def test_ingredient_has_at_most_one_nutrient_row(session):
    add_ingredient(session, "butter", **BUTTER)
    session.expunge_all()  # otherwise the session itself refuses the duplicate key
    session.add(IngredientNutrient(canonical_ingredient="butter", fdc_id=2,
                                   fdc_description="Butter, whipped", data_type="SR Legacy"))
    with pytest.raises(IntegrityError):
        session.flush()


def test_canonical_ingredient_names_are_unique(session):
    add_ingredient(session, "butter")
    session.expunge_all()
    session.add(CanonicalIngredient(name="butter", recipe_count=5))
    with pytest.raises(IntegrityError):
        session.flush()


@pytest.mark.parametrize("field", ["fdc_id", "fdc_description", "data_type"])
def test_nutrient_source_fields_are_required(session, field):
    add_ingredient(session, "butter")
    values = {"fdc_id": 1, "fdc_description": "Butter, salted", "data_type": "SR Legacy", field: None}
    session.add(IngredientNutrient(canonical_ingredient="butter", **values))
    with pytest.raises(IntegrityError):
        session.flush()


@pytest.mark.parametrize("column", NUTRIENT_COLUMNS)
def test_ingredient_nutrients_cannot_be_negative(session, column):
    add_ingredient(session, "butter")
    session.add(IngredientNutrient(canonical_ingredient="butter", fdc_id=1, fdc_description="x",
                                   data_type="SR Legacy", **{column: -0.1}))
    with pytest.raises(IntegrityError):
        session.flush()


def test_deleting_ingredient_deletes_its_nutrients_and_preferences(session):
    user = add_user(session, "cook")
    add_ingredient(session, "butter", **BUTTER)
    add_ingredient(session, "peanuts", energy_kcal=567.0)
    session.add_all([UserIngredientPreference(user_id=user.id, canonical_ingredient=name, kind="avoid")
                     for name in ("butter", "peanuts")])
    session.flush()

    session.execute(CanonicalIngredient.__table__.delete().where(CanonicalIngredient.name == "butter"))
    session.expire_all()

    assert session.scalars(select(IngredientNutrient.canonical_ingredient)).all() == ["peanuts"]
    assert session.scalars(select(UserIngredientPreference.canonical_ingredient)).all() == ["peanuts"]
    assert count(session, User) == 1


def test_renaming_ingredient_carries_its_nutrients_and_preferences(session):
    user = add_user(session, "cook")
    add_ingredient(session, "catsup", energy_kcal=101.0)
    session.add(UserIngredientPreference(user_id=user.id, canonical_ingredient="catsup", kind="dislike"))
    session.flush()

    session.execute(CanonicalIngredient.__table__.update()
                    .where(CanonicalIngredient.name == "catsup").values(name="ketchup"))
    session.expire_all()

    assert session.scalars(select(IngredientNutrient.canonical_ingredient)).all() == ["ketchup"]
    assert session.scalars(select(UserIngredientPreference.canonical_ingredient)).all() == ["ketchup"]


def test_recipe_ingredients_join_to_their_nutrients(session):
    """The intended lookup: a recipe's ingredient names joined to their nutrient
    rows by name. Names with no USDA match are simply absent."""
    recipe = add_recipe(session, "Buttered peas", one_hot(0), ["butter", "peas", "patience"])
    add_ingredient(session, "butter", **BUTTER)
    add_ingredient(session, "peas", energy_kcal=81.0)
    add_ingredient(session, "patience")  # canonical, but not a food
    add_ingredient(session, "salt", energy_kcal=0.0)  # not in the recipe

    rows = session.execute(
        select(IngredientNutrient.canonical_ingredient, IngredientNutrient.energy_kcal)
        .join(RecipeMetadata,
              IngredientNutrient.canonical_ingredient == any_(RecipeMetadata.canonical_ingredients))
        .where(RecipeMetadata.recipe_id == recipe.id)
        .order_by(IngredientNutrient.canonical_ingredient)
    ).all()
    assert [tuple(r) for r in rows] == [("butter", 717.0), ("peas", 81.0)]


def test_ingredient_nutrient_to_dict(session):
    add_ingredient(session, "butter", **BUTTER)
    data = db.session.get(IngredientNutrient, "butter").to_dict()
    assert data["ingredient"] == "butter"
    assert data["per_100g"]["sodium_mg"] == 643.0
    assert data["portions"][0] == {"amount": 1.0, "unit": "cup", "grams": 227.0}


# --- ingredient preferences ---

def add_preference(session, user: User, ingredient: str, kind: str = "avoid") -> UserIngredientPreference:
    preference = UserIngredientPreference(user_id=user.id, canonical_ingredient=ingredient, kind=kind)
    session.add(preference)
    session.flush()
    return preference


def test_preference_round_trips(session):
    user = add_user(session, "cook")
    add_ingredient(session, "peanuts")
    add_preference(session, user, "peanuts", "avoid")
    session.expire_all()

    stored = db.session.get(UserIngredientPreference, (user.id, "peanuts"))
    assert stored.kind == "avoid"
    assert stored.created_at is not None
    assert stored.to_dict()["ingredient"] == "peanuts"


def test_preference_kind_can_be_changed(session):
    user = add_user(session, "cook")
    add_ingredient(session, "cilantro")
    preference = add_preference(session, user, "cilantro", "dislike")
    preference.kind = "avoid"
    session.flush()
    session.expire_all()
    assert db.session.get(UserIngredientPreference, (user.id, "cilantro")).kind == "avoid"


def test_one_preference_per_user_and_ingredient(session):
    cook, other = add_user(session, "cook"), add_user(session, "other")
    add_ingredient(session, "peanuts")
    add_ingredient(session, "cilantro")
    add_preference(session, cook, "peanuts", "avoid")
    add_preference(session, cook, "cilantro", "dislike")  # same user, another ingredient
    add_preference(session, other, "peanuts", "dislike")  # same ingredient, another user
    session.expunge_all()  # otherwise the session itself refuses the duplicate key
    session.add(UserIngredientPreference(user_id=cook.id, canonical_ingredient="peanuts", kind="dislike"))
    with pytest.raises(IntegrityError):
        session.flush()


@pytest.mark.parametrize("kind", ["allergic", "AVOID", "", None])
def test_preference_kind_must_be_avoid_or_dislike(session, kind):
    user = add_user(session, "cook")
    add_ingredient(session, "peanuts")
    session.add(UserIngredientPreference(user_id=user.id, canonical_ingredient="peanuts", kind=kind))
    with pytest.raises(IntegrityError):
        session.flush()


def test_preference_rejects_an_ingredient_that_is_not_canonical(session):
    user = add_user(session, "cook")
    session.add(UserIngredientPreference(user_id=user.id, canonical_ingredient="unicorn", kind="avoid"))
    with pytest.raises(IntegrityError):
        session.flush()


def test_preference_rejects_missing_user(session):
    add_ingredient(session, "peanuts")
    session.add(UserIngredientPreference(user_id=999, canonical_ingredient="peanuts", kind="avoid"))
    with pytest.raises(IntegrityError):
        session.flush()


def test_removing_preference_keeps_user_and_ingredient(session):
    user = add_user(session, "cook")
    add_ingredient(session, "peanuts")
    preference = add_preference(session, user, "peanuts")

    session.delete(preference)
    session.flush()

    assert count(session, UserIngredientPreference) == 0
    assert count(session, User) == 1
    assert count(session, CanonicalIngredient) == 1


def test_deleting_user_deletes_their_preferences_but_not_ingredients(session):
    cook, other = add_user(session, "cook"), add_user(session, "other")
    add_ingredient(session, "peanuts")
    add_preference(session, cook, "peanuts")
    add_preference(session, other, "peanuts")

    session.execute(User.__table__.delete().where(User.id == cook.id))
    session.expire_all()

    assert session.scalars(select(UserIngredientPreference.user_id)).all() == [other.id]
    assert count(session, CanonicalIngredient) == 1


def test_avoided_ingredients_filter_recipes(session):
    """The intended use: leave out recipes containing anything the user avoids.
    A dislike does not exclude a recipe, and the match is on the exact name."""
    cook = add_user(session, "cook")
    for name in ("peanuts", "cilantro", "peanut butter"):
        add_ingredient(session, name)
    add_preference(session, cook, "peanuts", "avoid")
    add_preference(session, cook, "cilantro", "dislike")
    add_recipe(session, "Satay", one_hot(0), ["chicken", "peanuts"])
    salsa = add_recipe(session, "Salsa", one_hot(1), ["tomatoes", "cilantro"])
    cookies = add_recipe(session, "Cookies", one_hot(2), ["flour", "peanut butter"])

    avoided = session.scalars(select(UserIngredientPreference.canonical_ingredient).where(
        UserIngredientPreference.user_id == cook.id, UserIngredientPreference.kind == "avoid")).all()
    allowed = session.scalars(select(RecipeMetadata.recipe_id).where(
        ~RecipeMetadata.canonical_ingredients.overlap(avoided)).order_by(RecipeMetadata.recipe_id)).all()

    assert allowed == [salsa.id, cookies.id]  # "peanut butter" is a different name from "peanuts"


# --- meal log nutrients ---

def test_meal_log_extra_nutrients_round_trip_and_default_to_null(session):
    from app.models.meal import EXTRA_NUTRIENTS, MealLog

    user = add_user(session, "cook")
    full = MealLog(user_id=user.id, name="Chili", calories=600, protein_g=35, eaten_on=date(2026, 11, 11),
                   **{n: 1.5 for n in EXTRA_NUTRIENTS})
    bare = MealLog(user_id=user.id, name="Apple", calories=95, protein_g=0, eaten_on=date(2026, 11, 11))
    session.add_all([full, bare])
    session.flush()
    session.expire_all()
    assert all(getattr(db.session.get(MealLog, full.id), n) == 1.5 for n in EXTRA_NUTRIENTS)
    assert all(getattr(db.session.get(MealLog, bare.id), n) is None for n in EXTRA_NUTRIENTS)


@pytest.mark.parametrize("column", ["fat_g", "carbs_g", "fiber_g", "sugars_g", "sodium_mg",
                                    "saturated_fat_g", "cholesterol_mg"])
def test_meal_log_nutrients_cannot_be_negative(session, column):
    from app.models.meal import MealLog

    user = add_user(session, "cook")
    session.add(MealLog(user_id=user.id, name="x", calories=1, protein_g=0, eaten_on=date(2026, 11, 11),
                        **{column: -0.1}))
    with pytest.raises(IntegrityError):
        session.flush()
