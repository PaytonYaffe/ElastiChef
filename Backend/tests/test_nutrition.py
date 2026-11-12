"""Nutrition breakdown tests. Fake USDA and fake Gemini, so no network or quota.

The numbers are checked by hand: e.g. 220 g of a food with 380 kcal / 100 g = 836 kcal.
"""

from __future__ import annotations

import json

import pytest

from app.rag.generator import BaseGenerator, GenerationError, RateLimited
from app.rag.nutrition import (
    NutritionService,
    RecipeNotFound,
    UsdaFoodCache,
    search_words,
    stated_servings,
)

BROWN_SUGAR = {"fdcId": 1, "description": "Sugars, brown", "foodNutrients": [
    {"nutrientId": 1008, "unitName": "KCAL", "value": 380},
    {"nutrientId": 1003, "unitName": "G", "value": 0.1},
    {"nutrientId": 1005, "unitName": "G", "value": 98},
]}
BUTTER = {"fdcId": 2, "description": "Butter, salted", "foodNutrients": [
    {"nutrientId": 1008, "unitName": "KCAL", "value": 717},
    {"nutrientId": 1004, "unitName": "G", "value": 81},
    {"nutrientId": 1093, "unitName": "MG", "value": 643},
]}
USDA = {"brown sugar": BROWN_SUGAR, "butter": BUTTER}

RECIPE = ("Brown Sugar Butter", '["1 c. firmly packed brown sugar", "2 Tbsp. butter", "salt to taste"]',
          ["brown sugar", "butter", "salt"])


class FakeUsda:
    def __init__(self, results=None):
        self.searched = []
        self.results = results or {name: [food] for name, food in USDA.items()}

    def find_foods(self, name, n=5):
        self.searched.append(name)
        return self.results.get(name, [])[:n]


class FakeGemini(BaseGenerator):
    """Returns a fixed JSON answer and remembers the prompt."""

    def __init__(self, answer):
        self.answer, self.prompts = answer, []

    @property
    def model_name(self):
        return "fake"

    def generate_json(self, system, prompt, schema):
        self.prompts.append(prompt)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


GOOD_ANSWER = {"lines": [
    {"line": 1, "food": 1, "grams": 220, "note": None},
    {"line": 2, "food": 2, "grams": 28, "note": None},
    {"line": 3, "food": None, "grams": None, "note": "to taste"},
], "servings": 4}


class FakeSession:
    def __init__(self, row):
        self.row = row

    def execute(self, sql, params=None):
        return self

    def first(self):
        if self.row is None:
            return None
        title, ingredients, names, *rest = self.row
        directions = rest[0] if rest else '["Mix."]'
        return type("Row", (), {"title": title, "ingredients": ingredients, "directions": directions,
                                "canonical_ingredients": names})


class FakeLocal:
    """Stands in for the ingredient_nutrients table. `foods=None` = table not loaded."""

    def __init__(self, foods=None):
        self.foods, self.asked = foods, []

    def find(self, names):
        self.asked.append(list(names))
        if self.foods is None:
            return None
        return {n: self.foods[n] for n in names if n in self.foods}


def service(tmp_path, answer=GOOD_ANSWER, row=RECIPE, usda=None, local=None):
    """By default no local table, so foods come from the (fake) USDA API."""
    return NutritionService(FakeGemini(answer), usda or FakeUsda(),
                            session_factory=lambda: FakeSession(row),
                            cache=UsdaFoodCache(tmp_path / "foods.json"),
                            local=local or FakeLocal())


def test_each_line_gets_its_own_contribution(tmp_path):
    result = service(tmp_path).breakdown(42)

    sugar, butter, salt = result.ingredients
    assert sugar.line == "1 c. firmly packed brown sugar"
    assert sugar.usda_food == "Sugars, brown"
    assert sugar.grams == 220
    assert sugar.calories == 836          # 380 * 220 / 100
    assert sugar.carbs_g == 215.6         # 98 * 2.2
    assert butter.fat_g == 22.7           # 81 * 0.28
    assert butter.sodium_mg == 180        # 643 * 0.28, whole mg
    assert salt.grams is None and salt.note == "to taste"


def test_totals_and_per_serving(tmp_path):
    result = service(tmp_path).breakdown(42)

    assert result.totals["calories"] == 1037   # 836 + 717 * 0.28 = 836 + 200.76
    assert result.servings_estimate == 4
    assert result.per_serving["calories"] == 259
    assert result.unmatched == ["salt to taste"]
    assert result.estimated is True


def test_gemini_sees_raw_lines_and_numbered_foods(tmp_path):
    svc = service(tmp_path)
    svc.breakdown(42)

    prompt = svc.generator.prompts[0]
    assert "1. 1 c. firmly packed brown sugar" in prompt
    assert '1. Sugars, brown (for "brown sugar")' in prompt
    assert '2. Butter, salted (for "butter")' in prompt


def test_bad_food_numbers_and_silly_grams_are_not_guessed(tmp_path):
    answer = {"lines": [
        {"line": 1, "food": 9, "grams": 220, "note": None},       # no food 9
        {"line": 2, "food": 2, "grams": 99999, "note": None},     # 100 kg of butter
    ], "servings": None}

    result = service(tmp_path, answer=answer).breakdown(42)

    assert result.unmatched == RECIPE_LINES
    assert result.totals["calories"] == 0
    assert result.per_serving is None
    assert result.ingredients[2].note == "Not read."  # Gemini skipped line 3


RECIPE_LINES = ["1 c. firmly packed brown sugar", "2 Tbsp. butter", "salt to taste"]


def test_results_are_reused_so_gemini_is_asked_once(tmp_path):
    svc = service(tmp_path)

    svc.breakdown(42)
    svc.breakdown(42)

    assert len(svc.generator.prompts) == 1


def test_usda_lookups_are_saved_to_a_file(tmp_path):
    first = FakeUsda()
    service(tmp_path, usda=first).breakdown(42)
    # the lines' own words ("brown sugar", "butter", "salt") repeat the names, so no extra searches
    assert first.searched == ["brown sugar", "butter", "salt"]

    second = FakeUsda()
    service(tmp_path, usda=second).breakdown(42)
    assert second.searched == []  # all three came from the file, even "salt" (not found)

    saved = json.loads((tmp_path / "foods.json").read_text())
    assert saved["salt"] == [] and saved["butter"][0]["fdc_id"] == 2


def test_gemini_chooses_among_several_candidates(tmp_path):
    """USDA's top hit for "butter" can be ghee; Gemini sees both and picks."""
    ghee = {"fdcId": 3, "description": "Butter, Clarified butter (ghee)", "foodNutrients": [
        {"nutrientId": 1008, "unitName": "KCAL", "value": 876}]}
    usda = FakeUsda({"brown sugar": [BROWN_SUGAR], "butter": [ghee, BUTTER]})
    answer = {"lines": [
        {"line": 1, "food": 1, "grams": 220, "note": None},
        {"line": 2, "food": 3, "grams": 28, "note": None},  # 3 = "Butter, salted", not 2 = ghee
    ], "servings": None}
    svc = service(tmp_path, answer=answer, usda=usda)

    result = svc.breakdown(42)

    prompt = svc.generator.prompts[0]
    assert '2. Butter, Clarified butter (ghee) (for "butter")' in prompt
    assert '3. Butter, salted (for "butter")' in prompt
    assert result.ingredients[1].usda_food == "Butter, salted"
    assert result.ingredients[1].calories == 201  # 717 * 0.28, not ghee's 876


@pytest.mark.parametrize("line, words", [
    ("1/2 c. evaporated milk", "evaporated milk"),
    ("1/2 c. broken nuts (pecans)", "nuts pecans"),
    ("2 Tbsp. butter or margarine", "butter margarine"),
    ("salt to taste", "salt"),
    ("1 (8 oz.) pkg. cream cheese, softened", "cream cheese"),
])
def test_search_words_keep_only_the_food(line, words):
    assert search_words(line) == words


def test_line_words_are_searched_too(tmp_path):
    """The cleaned name is just "milk"; the line says "evaporated milk"."""
    usda = FakeUsda()
    svc = NutritionService(FakeGemini(GOOD_ANSWER), usda,
                           session_factory=lambda: FakeSession(
                               ("Fudge", '["1/2 c. evaporated milk"]', ["milk"])),
                           cache=UsdaFoodCache(tmp_path / "foods.json"), local=FakeLocal())

    svc.breakdown(7)

    assert usda.searched == ["milk", "evaporated milk"]


# --- the local ingredient_nutrients table -------------------------------------------

LOCAL_SUGAR = {"fdc_id": 11, "description": "Sugars, brown", "portions": [],
               "nutrients": {"calories": 380, "protein_g": 0.1, "carbs_g": 98}}
LOCAL_BUTTER = {"fdc_id": 12, "description": "Butter, salted",
                "nutrients": {"calories": 717, "fat_g": 81, "sodium_mg": 643},
                "portions": [{"unit": "tbsp", "grams": 14.2, "amount": 1.0},
                             {"unit": "stick", "grams": 113.0, "amount": 1.0}]}


def test_local_table_foods_are_used_without_calling_usda(tmp_path):
    usda = FakeUsda()
    local = FakeLocal({"brown sugar": LOCAL_SUGAR, "butter": LOCAL_BUTTER, "salt": LOCAL_SUGAR})
    svc = service(tmp_path, usda=usda, local=local)

    result = svc.breakdown(42)

    assert usda.searched == []
    sugar, butter, _ = result.ingredients
    assert sugar.usda_food == "Sugars, brown" and sugar.calories == 836   # 380 * 2.2
    assert butter.fat_g == 22.7 and "/12/" in butter.usda_link           # 81 * 0.28, fdc 12


def test_gemini_sees_the_tables_portion_weights(tmp_path):
    svc = service(tmp_path, local=FakeLocal({"brown sugar": LOCAL_SUGAR, "butter": LOCAL_BUTTER}))

    svc.breakdown(42)

    prompt = svc.generator.prompts[0]
    assert '1. Sugars, brown (for "brown sugar")' in prompt   # no portions listed
    assert '2. Butter, salted (for "butter"; 1 tbsp = 14.2 g, 1 stick = 113 g)' in prompt


def test_names_missing_from_the_table_fall_back_to_usda(tmp_path):
    """"butter" is in the table; "brown sugar" and "salt" are not, so only they hit the API."""
    usda = FakeUsda()
    svc = service(tmp_path, usda=usda, local=FakeLocal({"butter": LOCAL_BUTTER}))

    result = svc.breakdown(42)

    assert usda.searched == ["brown sugar", "salt"]
    assert result.ingredients[0].usda_food == "Sugars, brown"   # from the API (fdc 1)
    prompt = svc.generator.prompts[0]
    assert '2. Butter, salted (for "butter"; 1 tbsp = 14.2 g' in prompt   # from the table


def test_a_lines_own_words_only_use_the_table(tmp_path):
    """"evaporated milk" (from the line) is found locally; the API is never asked for it."""
    usda = FakeUsda()
    evaporated = {"fdc_id": 13, "description": "Milk, evaporated", "portions": [],
                  "nutrients": {"calories": 107}}
    svc = NutritionService(FakeGemini(GOOD_ANSWER), usda,
                           session_factory=lambda: FakeSession(
                               ("Fudge", '["1/2 c. evaporated milk", "1 c. walnut halves"]', ["milk"])),
                           cache=UsdaFoodCache(tmp_path / "foods.json"),
                           local=FakeLocal({"evaporated milk": evaporated}))

    svc.breakdown(7)

    assert usda.searched == ["milk"]   # a cleaned name missing locally; "walnut halves" is skipped
    assert '"evaporated milk"' in svc.generator.prompts[0]


@pytest.mark.db
def test_local_foods_reads_the_real_table(session):
    from sqlalchemy.orm import sessionmaker

    from app.extensions import db
    from app.models.nutrition import CanonicalIngredient, IngredientNutrient
    from app.rag.nutrition import LocalFoods

    local = LocalFoods(lambda: sessionmaker(bind=db.engine))
    assert local.find(["butter"]) is None   # empty table = not loaded yet

    session.add_all([CanonicalIngredient(name="butter", recipe_count=10),
                     CanonicalIngredient(name="saffron", recipe_count=1)])
    session.flush()
    session.add(IngredientNutrient(
        canonical_ingredient="butter", fdc_id=173410, fdc_description="Butter, salted",
        data_type="SR Legacy", energy_kcal=717, protein_g=0.85, fat_g=81.1, carbs_g=0.06,
        sodium_mg=643, portions=[{"unit": "tbsp", "grams": 14.2, "amount": 1.0}]))
    session.commit()

    found = local.find(["butter", "saffron"])

    assert list(found) == ["butter"]   # saffron has no nutrient row
    assert found["butter"] == {
        "fdc_id": 173410, "description": "Butter, salted",
        "nutrients": {"calories": 717, "protein_g": 0.85, "fat_g": 81.1, "carbs_g": 0.06,
                      "sodium_mg": 643},   # fiber/sugars are null in the row: left out, not 0
        "portions": [{"unit": "tbsp", "grams": 14.2, "amount": 1.0}],
    }


@pytest.mark.parametrize("title, directions, servings", [
    ("Rice", ["Cook.", "Makes 6 servings, about 3/4 cup each."], 6),
    ("Stew", ["Serves 4-6."], 4),          # a range: the smaller number
    ("Pie", ["Yield: 8"], 8),
    ("Soup", ["Yields 10 portions."], 10),
    ("Salad (4 servings)", ["Toss."], 4),
    ("Toast", ["Toast the bread."], None),
])
def test_stated_servings(title, directions, servings):
    assert stated_servings(title, directions) == servings


def test_recipe_stated_servings_beat_geminis_guess(tmp_path):
    """Gemini only sees the ingredient lines; it guessed 4 for a recipe that says 6."""
    row = (*RECIPE, '["Mix well.", "Makes 6 servings."]')

    result = service(tmp_path, row=row).breakdown(42)   # GOOD_ANSWER guesses 4

    assert result.servings_estimate == 6
    assert result.per_serving["calories"] == 173  # 1036.76 / 6


def test_unknown_recipe(tmp_path):
    with pytest.raises(RecipeNotFound):
        service(tmp_path, row=None).breakdown(999)


def test_gemini_errors_pass_through(tmp_path):
    with pytest.raises(GenerationError):
        service(tmp_path, answer=GenerationError("bad JSON")).breakdown(42)


# --- GET /api/recipes/<id>/nutrition (needs the database for the app) ---------


class _FakeService:
    def __init__(self, result=None, error=None):
        self.result, self.error = result, error

    def breakdown(self, recipe_id):
        if self.error:
            raise self.error
        return self.result


def _recipe(session, owner_id=None):
    from app.models.recipe import Recipe

    recipe = Recipe(title="Brown Sugar Butter", ingredients=RECIPE[1], directions='["Mix."]',
                    owner_id=owner_id)
    session.add(recipe)
    session.commit()
    return recipe.id


@pytest.mark.db
def test_api_returns_the_breakdown(client, session, monkeypatch, tmp_path):
    recipe_id = _recipe(session)
    result = service(tmp_path).breakdown(recipe_id)
    monkeypatch.setattr("app.routes.nutrition.get_nutrition_service", lambda: _FakeService(result))

    resp = client.get(f"/api/recipes/{recipe_id}/nutrition")

    assert resp.status_code == 200
    body = resp.get_json()
    assert body["title"] == "Brown Sugar Butter"
    assert body["totals"]["calories"] == 1037
    assert body["ingredients"][0]["grams"] == 220


@pytest.mark.db
@pytest.mark.parametrize("error, status", [
    (RecipeNotFound("nope"), 404),
    (RateLimited("slow"), 429),
    (GenerationError("broken"), 502),
])
def test_api_errors(client, session, monkeypatch, error, status):
    recipe_id = _recipe(session)
    monkeypatch.setattr("app.routes.nutrition.get_nutrition_service", lambda: _FakeService(error=error))

    assert client.get(f"/api/recipes/{recipe_id}/nutrition").status_code == status


@pytest.mark.db
def test_api_unknown_recipe_is_404_without_calling_gemini(client, monkeypatch):
    called = []
    monkeypatch.setattr("app.routes.nutrition.get_nutrition_service", lambda: called.append(1))

    assert client.get("/api/recipes/999999/nutrition").status_code == 404
    assert called == []


@pytest.mark.db
def test_api_hides_someone_elses_private_recipe(make_client, session, monkeypatch, tmp_path):
    alice, bob = make_client("alice"), make_client("bob")
    private = _recipe(session, owner_id=alice.user_id)
    monkeypatch.setattr("app.routes.nutrition.get_nutrition_service",
                        lambda: _FakeService(service(tmp_path).breakdown(private)))

    assert bob.get(f"/api/recipes/{private}/nutrition").status_code == 404
    assert alice.get(f"/api/recipes/{private}/nutrition").status_code == 200


def test_to_dict_is_json_ready(tmp_path):
    data = service(tmp_path).breakdown(42).to_dict()

    assert json.loads(json.dumps(data))["ingredients"][0]["usda_link"].endswith("/food-details/1/nutrients")
