"""Tests for DataLoading/load_usda_nutrients.py.

Everything runs offline on made-up USDA records: no download, and no embedding
model (similarities are passed in directly). Only the tests marked `db` need
the Postgres container.
"""

from __future__ import annotations

import csv
import importlib.util
import json
import sys
import zipfile
from pathlib import Path

import numpy as np
import pytest
from sqlalchemy import func, select

LOADER_PATH = Path(__file__).resolve().parents[2] / "DataLoading" / "load_usda_nutrients.py"

# The script isn't in a package, so load it by path.
_spec = importlib.util.spec_from_file_location("load_usda_nutrients", LOADER_PATH)
loader = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = loader
_spec.loader.exec_module(loader)


def record(description, fdc_id=1, data_type="SR Legacy", category="Vegetables",
           nutrients=((1008, "kcal", 100.0),), portions=()):
    """A USDA food record shaped like the ones in the downloads."""
    return {
        "fdcId": fdc_id,
        "description": description,
        "dataType": data_type,
        "foodCategory": {"description": category},
        "foodNutrients": [{"nutrient": {"id": i, "unitName": unit}, "amount": amount}
                          for i, unit, amount in nutrients],
        "foodPortions": list(portions),
    }


def food(description, **kwargs):
    return loader.make_food(record(description, **kwargs))


def match(names, foods, similarities, **kwargs):
    """Run the matcher with a given similarity for each (name, food) pair.
    An identity matrix for the foods makes the dot product return it unchanged."""
    return loader.match_ingredients(names, np.array(similarities, dtype=float), foods,
                                    np.eye(len(foods)), **kwargs)


# --- words ---

@pytest.mark.parametrize("name, expected", [
    ("Tomatoes", ["tomato"]),
    ("Sugars, brown", ["sugar", "brown"]),
    ("bay leaves", ["bay", "leaf"]),
    ("Peaches", ["peach"]),
    ("berries", ["berry"]),
    ("swiss cheese", ["swiss", "cheese"]),   # "ss" is not a plural
    ("couscous", ["couscous"]),              # nor is "us"
    ("Milk, whole, 3.25% milkfat", ["milk", "whole", "milkfat"]),
    ("123", []),
])
def test_words_are_lowercase_and_singular(name, expected):
    assert loader.words(name) == expected


# --- nutrients ---

def test_extract_nutrients_reads_our_columns_by_id():
    butter = record("Butter, salted", nutrients=[
        (1008, "kcal", 717), (1003, "g", 0.85), (1004, "g", 81.11), (1005, "g", 0.06),
        (1079, "g", 0.0), (2000, "g", 0.06), (1093, "mg", 643), (1258, "g", 51.368),
        (1253, "mg", 215), (1051, "g", 15.87),  # water: not one of our columns
    ])
    assert loader.extract_nutrients(butter) == {
        "energy_kcal": 717.0, "protein_g": 0.85, "fat_g": 81.11, "carbs_g": 0.06, "fiber_g": 0.0,
        "sugars_g": 0.06, "sodium_mg": 643.0, "saturated_fat_g": 51.368, "cholesterol_mg": 215.0,
    }


def test_extract_nutrients_uses_the_ids_foundation_foods_use():
    """Foundation foods often have no 1008 energy or 2000 sugars."""
    kale = record("Kale, raw", data_type="Foundation", nutrients=[
        (2047, "kcal", 43.1), (2048, "kcal", 35.0), (1063, "g", 0.8), (1062, "kJ", 180.0)])
    assert loader.extract_nutrients(kale) == {"energy_kcal": 43.1, "sugars_g": 0.8}


def test_extract_nutrients_prefers_the_standard_energy_id():
    both = record("x", nutrients=[(2047, "kcal", 43.1), (1008, "kcal", 40.0)])
    assert loader.extract_nutrients(both)["energy_kcal"] == 40.0


def test_extract_nutrients_accepts_uppercase_units_and_skips_wrong_ones():
    odd = record("x", nutrients=[(1008, "KCAL", 50), (1003, "MG", 900), (1093, "MG", 12)])
    assert loader.extract_nutrients(odd) == {"energy_kcal": 50.0, "sodium_mg": 12.0}


def test_extract_nutrients_leaves_out_what_is_missing():
    food_record = record("x", nutrients=[(1008, "kcal", 50)])
    food_record["foodNutrients"].append({"nutrient": {"id": 1003, "unitName": "g"}})  # no amount
    assert loader.extract_nutrients(food_record) == {"energy_kcal": 50.0}
    assert loader.extract_nutrients({"description": "x"}) == {}


def test_extract_nutrients_raises_slightly_negative_values_to_zero():
    """USDA's carbohydrate "by difference" comes out below zero for some meats,
    and the database rejects negative nutrients."""
    pork = record("Pork, chop, center cut, raw", nutrients=[(1008, "kcal", 138), (1005, "g", -0.562)])
    assert loader.extract_nutrients(pork)["carbs_g"] == 0.0


# --- portions ---

def test_extract_portions_reads_sr_legacy_units_in_usda_order():
    butter = record("Butter, salted", portions=[
        {"amount": 1.0, "modifier": "cup", "gramWeight": 227.0, "sequenceNumber": 3,
         "measureUnit": {"name": "undetermined"}},
        {"amount": 1.0, "modifier": "tbsp", "gramWeight": 14.2, "sequenceNumber": 2,
         "measureUnit": {"name": "undetermined"}},
        {"amount": 3.0, "modifier": "cloves", "gramWeight": 9.0, "sequenceNumber": 4},
    ])
    assert loader.extract_portions(butter) == [
        {"amount": 1.0, "unit": "tbsp", "grams": 14.2},
        {"amount": 1.0, "unit": "cup", "grams": 227.0},
        {"amount": 3.0, "unit": "cloves", "grams": 9.0},
    ]


def test_extract_portions_reads_foundation_units():
    hummus = record("Hummus, commercial", data_type="Foundation", portions=[
        {"amount": 2.0, "measureUnit": {"name": "tablespoon"}, "modifier": "", "gramWeight": 33.9},
        {"amount": 1.0, "measureUnit": {"name": "RACC"}, "gramWeight": 30.0},
        {"amount": 1.0, "measureUnit": {"name": "cup"}, "modifier": "chopped", "gramWeight": 160.0},
    ])
    assert loader.extract_portions(hummus) == [
        {"amount": 2.0, "unit": "tablespoon", "grams": 33.9},
        {"amount": 1.0, "unit": "serving", "grams": 30.0},
        {"amount": 1.0, "unit": "cup chopped", "grams": 160.0},
    ]


def test_extract_portions_drops_unusable_and_repeated_entries():
    messy = record("x", portions=[
        {"amount": 1.0, "modifier": "cup", "gramWeight": 100.0},
        {"amount": 1.0, "modifier": "cup", "gramWeight": 100.0},              # repeated
        {"amount": 1.0, "modifier": "slice", "gramWeight": 0},                # no weight
        {"amount": 1.0, "modifier": "piece"},                                 # no weight
        {"amount": 1.0, "measureUnit": {"name": "undetermined"}, "gramWeight": 5.0},  # no unit
    ])
    assert loader.extract_portions(messy) == [{"amount": 1.0, "unit": "cup", "grams": 100.0}]
    assert loader.extract_portions({"description": "x"}) == []


# --- foods ---

def test_make_food_finds_the_words_that_name_the_food():
    cinnamon = food("Spices, cinnamon, ground")
    assert cinnamon.lead == {"spice"}
    assert cinnamon.head == {"spice", "cinnamon"}  # "Spices" only names the group
    assert cinnamon.tokens == {"spice", "cinnamon", "ground"}

    assert food("Bread, egg").head == {"bread"}    # an egg bread, not an egg
    assert food("Oil, walnut").head == {"oil"}     # "oil" is not a group word


def test_make_food_cleans_the_description_and_spots_brands():
    assert food("Beef, tenderloin steak, raw").description == "Beef, tenderloin steak, raw"
    assert food("Salad dressing, KRAFT Mayo Light Mayonnaise").branded
    assert food("DENNY'S, onion rings").branded
    assert not food("Cheese, cheddar").branded
    assert not food("Apples, raw, with skin (Includes foods for USDA's Food Distribution Program)").branded


def test_load_foods_reads_zips_and_skips_what_cannot_be_an_ingredient(tmp_path):
    def write_zip(name, key, records):
        path = tmp_path / name
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("data.json", json.dumps({key: records}))
        return str(path)

    legacy = write_zip("sr.zip", "SRLegacyFoods", [
        record("Butter, salted", fdc_id=1),
        record("Babyfood, carrots", fdc_id=2, category="Baby Foods"),
        record("DENNY'S, onion rings", fdc_id=3, category="Restaurant Foods"),
        record("Mystery, no calories listed", fdc_id=4, nutrients=[(1003, "g", 1.0)]),
    ])
    foundation = write_zip("foundation.zip", "FoundationFoods", [
        record("Kale, raw", fdc_id=5, data_type="Foundation", nutrients=[(2047, "kcal", 43.1)]),
    ])

    foods = loader.load_foods([legacy, foundation])
    assert [(f.fdc_id, f.description, f.data_type) for f in foods] == [
        (1, "Butter, salted", "SR Legacy"), (5, "Kale, raw", "Foundation")]


def test_download_datasets_uses_files_already_there(tmp_path, monkeypatch):
    for name in ("FoodData_Central_sr_legacy_food_json_2018-04.zip",
                 "FoodData_Central_foundation_food_json_2025-04-24.zip",
                 "FoodData_Central_foundation_food_json_2026-10-29.zip"):
        (tmp_path / name).write_bytes(b"")

    def no_network(*args):
        raise AssertionError("should not download")
    monkeypatch.setattr(loader.urllib.request, "urlretrieve", no_network)

    paths = loader.download_datasets(str(tmp_path))
    assert [Path(p).name for p in paths] == [
        "FoodData_Central_sr_legacy_food_json_2018-04.zip",
        "FoodData_Central_foundation_food_json_2026-10-29.zip",  # the newest release
    ]


def test_download_datasets_fetches_what_is_missing(tmp_path, monkeypatch):
    fetched = []

    def fake_download(url, target):
        fetched.append(url)
        Path(target).write_bytes(b"zip")
    monkeypatch.setattr(loader.urllib.request, "urlretrieve", fake_download)

    paths = loader.download_datasets(str(tmp_path / "usda"))
    assert fetched == [loader.FDC_DOWNLOADS + default for _, default in loader.DATASETS]
    assert all(Path(p).read_bytes() == b"zip" for p in paths)
    assert not list((tmp_path / "usda").glob("*.tmp"))


# --- scoring ---

@pytest.mark.parametrize("ingredient, right, wrong", [
    ("eggs", "Egg, whole, raw, fresh", "Bread, egg"),                 # the food, not a food made with it
    ("walnuts", "Nuts, walnuts, english", "Oil, walnut"),
    ("cinnamon", "Spices, cinnamon, ground", "Bread, cinnamon"),
    ("garlic", "Garlic, raw", "Spices, garlic powder"),               # the plain form
    ("chicken", "Chicken, broilers or fryers, meat and skin, raw", "Chicken, meatless"),
    ("rice", "Rice, white, long-grain, regular, raw, enriched", "Rice, white, puffed"),
    ("olive oil", "Oil, olive, salad or cooking", "Oil, sunflower"),  # more of the name's words
    ("mayonnaise", "Salad dressing, mayonnaise, regular", "Salad dressing, KRAFT Mayo Light Mayonnaise"),
])
def test_score_prefers_the_right_kind_of_food(ingredient, right, wrong):
    """With equal similarity, the words decide."""
    name_words = loader.words(ingredient)
    assert loader.score(name_words, food(right), 0.7) > loader.score(name_words, food(wrong), 0.7)


def test_score_lets_the_words_outweigh_a_closer_embedding():
    """The reason for scoring at all: the embedding alone puts "eggs" nearer to
    "Bread, egg" than to the egg."""
    name_words = loader.words("eggs")
    assert loader.score(name_words, food("Egg, whole, raw, fresh"), 0.64) > \
        loader.score(name_words, food("Bread, egg"), 0.74)


def test_score_breaks_ties_toward_sr_legacy():
    """The same food is often in both datasets; SR Legacy has the fuller record."""
    name_words = loader.words("garlic")
    assert loader.score(name_words, food("Garlic, raw", data_type="SR Legacy"), 0.8) > \
        loader.score(name_words, food("Garlic, raw", data_type="Foundation"), 0.8)


# --- matching ---

def test_match_picks_the_best_food_and_reports_the_next_best():
    foods = [food("Bread, egg", fdc_id=1), food("Egg, whole, raw, fresh", fdc_id=2), food("Eggnog", fdc_id=3)]
    [result] = match(["eggs"], foods, [[0.74, 0.64, 0.70]])
    assert result.food.fdc_id == 2
    assert result.status == "matched"
    assert result.similarity == pytest.approx(0.64)
    assert result.runner_up in ("Bread, egg", "Eggnog")


def test_match_considers_foods_named_after_the_ingredient_even_if_not_nearest():
    foods = [food("Crackers, milk", fdc_id=1), food("Milk, whole, 3.25% milkfat", fdc_id=2)]
    [result] = match(["milk"], foods, [[0.7, 0.5]], shortlist=1)  # only the crackers are "nearest"
    assert result.food.fdc_id == 2


@pytest.mark.parametrize("ingredient, description, similarity, kept", [
    ("kosher salt", "Salt, table", 0.50, True),         # named after the main word: a low bar
    ("kosher salt", "Salt, table", 0.40, False),
    ("celery stalks", "Celery, raw", 0.65, True),       # shares a word, but not the main one
    ("celery stalks", "Celery, raw", 0.58, False),
    ("cilantro", "Coriander leaves, raw", 0.75, True),  # no shared word: only if very close
    ("patience", "Cheese, swiss", 0.60, False),
])
def test_match_keeps_only_plausible_foods(ingredient, description, similarity, kept):
    [result] = match([ingredient], [food(description)], [[similarity]])
    assert (result.food is not None) == kept
    assert result.status == ("matched" if kept else "no match")
    if not kept:
        assert result.runner_up == description  # still shown in the review file


def test_match_handles_a_name_with_no_words():
    [result] = match(["123"], [food("Butter, salted")], [[0.9]])
    assert (result.food, result.status) == (None, "no match")


def test_match_is_deterministic_when_scores_tie():
    foods = [food("Garlic, raw", fdc_id=9), food("Garlic, raw", fdc_id=4)]
    [result] = match(["garlic"], foods, [[0.8, 0.8]])
    assert result.food.fdc_id == 4


# --- overrides ---

def test_load_overrides_reads_comments_blanks_and_quoted_commas(tmp_path):
    path = tmp_path / "overrides.csv"
    path.write_text(
        "# hand-picked matches\n"
        "ingredient,fdc_description\n"
        "# --- staples ---\n"
        'flour,"Wheat flour, white, all-purpose, enriched, bleached"\n'
        "topping,\n"
        "ketchup,Catsup\n", encoding="utf-8")
    assert loader.load_overrides(str(path)) == {
        "flour": "Wheat flour, white, all-purpose, enriched, bleached", "topping": "", "ketchup": "Catsup"}
    assert loader.load_overrides(str(tmp_path / "missing.csv")) == {}


def test_apply_overrides_replaces_blanks_and_warns():
    foods = [food("Catsup", fdc_id=1, data_type="SR Legacy"),
             food("Catsup", fdc_id=2, data_type="Foundation"),
             food("Toppings, strawberry", fdc_id=3)]
    names = ["ketchup", "topping", "salt"]
    matches = [loader.Match(None, status="no match"), loader.Match(foods[2], 0.75), loader.Match(None)]

    warnings = loader.apply_overrides(names, matches, foods, {
        "ketchup": "catsup",       # case doesn't matter
        "topping": "",             # never match
        "salt": "Salt, tabel",     # typo: no such food
        "unicorn": "Catsup",       # not an ingredient
    })

    assert (matches[0].food.fdc_id, matches[0].status, matches[0].similarity) == (1, "override", None)
    assert (matches[1].food, matches[1].status) == (None, "override")
    assert matches[2].food is None  # left as it was
    assert len(warnings) == 2
    assert any("'salt'" in w and "Salt, tabel" in w for w in warnings)
    assert any("'unicorn'" in w for w in warnings)


def test_the_real_overrides_file_is_well_formed():
    """A repeated ingredient would silently lose its first line."""
    with open(loader.OVERRIDES_FILE, encoding="utf-8", newline="") as f:
        rows = list(csv.reader(line for line in f if not line.lstrip().startswith("#")))
    assert rows[0] == ["ingredient", "fdc_description"]
    assert all(len(row) == 2 for row in rows), [row for row in rows if len(row) != 2]
    names = [row[0] for row in rows[1:]]
    assert sorted(set(names)) == sorted(names)
    assert all(name == name.strip().lower() and name for name in names)
    assert loader.load_overrides() == {name: description for name, description in rows[1:]}


def test_write_review_lists_every_ingredient(tmp_path):
    butter = food("Butter, salted", fdc_id=173410, nutrients=[(1008, "kcal", 717)])
    path = tmp_path / "matches.csv"
    loader.write_review(str(path), [("butter", 500), ("flour", 400), ("patience", 100)], [
        loader.Match(butter, 0.7821, "matched", "Butter, without salt"),
        loader.Match(butter, None, "override"),
        loader.Match(None, 0.31, "no match", "Cheese, swiss"),
    ])
    with open(path, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert [r["ingredient"] for r in rows] == ["butter", "flour", "patience"]
    assert rows[0] == {
        "ingredient": "butter", "recipe_count": "500", "status": "matched", "similarity": "0.782",
        "fdc_description": "Butter, salted", "data_type": "SR Legacy", "fdc_id": "173410",
        "energy_kcal": "717.0", "next_best": "Butter, without salt"}
    assert (rows[1]["status"], rows[1]["similarity"]) == ("override", "")
    assert (rows[2]["fdc_description"], rows[2]["next_best"]) == ("", "Cheese, swiss")


# --- database ---

def add_recipe_with(session, ingredients):
    from app.models.recipe import Recipe, RecipeMetadata

    recipe = Recipe(title="t", ingredients="x", directions="y")
    session.add(recipe)
    session.flush()
    session.add(RecipeMetadata(recipe_id=recipe.id, canonical_ingredients=ingredients))
    session.flush()


@pytest.mark.db
def test_seed_adds_ingredients_used_often_enough(session):
    for ingredients in (["onion", "garlic"], ["onion", "garlic", "saffron"], ["onion"]):
        add_recipe_with(session, ingredients)

    seeded = loader.seed_canonical_ingredients(session.connection(), min_count=2)
    assert seeded == [("onion", 3), ("garlic", 2)]  # most used first; saffron is too rare


@pytest.mark.db
def test_seed_refreshes_counts_and_never_removes(session):
    from app.models.nutrition import CanonicalIngredient
    from app.models.user import User, UserIngredientPreference

    for ingredients in (["onion", "garlic"], ["onion", "garlic"]):
        add_recipe_with(session, ingredients)
    loader.seed_canonical_ingredients(session.connection(), min_count=2)
    user = User(username="cook", email="cook@example.com", password_hash="x")
    session.add(user)
    session.flush()
    session.add(UserIngredientPreference(user_id=user.id, canonical_ingredient="garlic", kind="avoid"))
    session.flush()

    add_recipe_with(session, ["onion", "leek"])
    seeded = loader.seed_canonical_ingredients(session.connection(), min_count=3)

    # garlic is below the new bar but stays: a preference points at it
    assert seeded == [("onion", 3), ("garlic", 2)]
    assert session.scalar(select(func.count()).select_from(CanonicalIngredient)) == 2
    assert session.scalar(select(func.count()).select_from(UserIngredientPreference)) == 1


@pytest.mark.db
def test_write_nutrients_replaces_the_table(session):
    from app.extensions import db
    from app.models.nutrition import CanonicalIngredient, IngredientNutrient

    session.add_all([CanonicalIngredient(name=name, recipe_count=100)
                     for name in ("butter", "flour", "patience")])
    session.flush()
    butter = food("Butter, salted", fdc_id=173410,
                  nutrients=[(1008, "kcal", 717), (1003, "g", 0.85), (1093, "mg", 643)],
                  portions=[{"amount": 1.0, "modifier": "cup", "gramWeight": 227.0}])
    flour = food("Wheat flour, white", fdc_id=168894, data_type="Foundation")
    names = ["butter", "flour", "patience"]

    written = loader.write_nutrients(session.connection(), names, [
        loader.Match(butter, 0.78), loader.Match(flour, 0.6), loader.Match(None, 0.2, "no match")])
    assert written == 2

    row = db.session.get(IngredientNutrient, "butter")
    assert (row.fdc_id, row.fdc_description, row.data_type) == (173410, "Butter, salted", "SR Legacy")
    assert row.match_score == pytest.approx(0.78)
    assert (row.energy_kcal, row.protein_g, row.sodium_mg) == (717.0, 0.85, 643.0)
    assert row.fiber_g is None  # USDA didn't list it
    assert row.grams_for("cup") == 227.0
    assert db.session.get(IngredientNutrient, "flour").portions == []
    assert db.session.get(IngredientNutrient, "patience") is None

    # a second run with different matches leaves only the new ones
    session.expire_all()
    written = loader.write_nutrients(session.connection(), names, [
        loader.Match(butter, None, "override"), loader.Match(None, status="override"), loader.Match(None)])
    assert written == 1
    assert session.scalars(select(IngredientNutrient.canonical_ingredient)).all() == ["butter"]
    assert db.session.get(IngredientNutrient, "butter").match_score is None  # picked by hand


@pytest.mark.db
def test_write_nutrients_with_no_matches_empties_the_table(session):
    from app.models.nutrition import CanonicalIngredient, IngredientNutrient

    session.add(CanonicalIngredient(name="butter", recipe_count=100))
    session.flush()
    loader.write_nutrients(session.connection(), ["butter"], [loader.Match(food("Butter, salted"), 0.8)])
    assert loader.write_nutrients(session.connection(), ["butter"], [loader.Match(None)]) == 0
    assert session.scalar(select(func.count()).select_from(IngredientNutrient)) == 0
