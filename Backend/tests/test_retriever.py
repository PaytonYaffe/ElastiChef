"""Retriever tests.

  * Most tests run offline, with fake USDA responses.
  * `db` tests need the local Postgres database (skipped without it).
  * The `live` test calls the real USDA API (skipped without FDC_API_KEY).
"""

from __future__ import annotations

import io
import json
import os
import urllib.error

import pytest

from app.rag.embedder import DEFAULT_DIM, BaseEmbedder
from app.rag.retriever import (
    BaseRetriever,
    CompositeRetriever,
    PgVectorRecipeRetriever,
    RetrievalError,
    RetrievedChunk,
    UsdaNutritionRetriever,
    food_to_passage,
    full_link,
    recipe_to_passage,
    usda_query,
)

# A shortened copy of a real USDA search result, so tests don't need the internet.
ROAST_CHICKEN = {
    "fdcId": 171477,
    "description": "Chicken, broilers or fryers, breast, meat only, cooked, roasted",
    "dataType": "SR Legacy",
    "score": 812.4,
    "foodNutrients": [
        {"nutrientId": 1003, "nutrientName": "Protein", "unitName": "G", "value": 31.0},
        {"nutrientId": 1004, "nutrientName": "Total lipid (fat)", "unitName": "G", "value": 3.57},
        {"nutrientId": 1005, "nutrientName": "Carbohydrate, by difference", "unitName": "G", "value": 0.0},
        {"nutrientId": 1008, "nutrientName": "Energy", "unitName": "KCAL", "value": 165},
        {"nutrientId": 1093, "nutrientName": "Sodium, Na", "unitName": "MG", "value": 74},
        {"nutrientId": 1051, "nutrientName": "Water", "unitName": "G", "value": 65.3},
    ],
}


def chunk(source: str, n: int) -> RetrievedChunk:
    return RetrievedChunk(source=source, source_id=n, title=f"{source} {n}", text="t", score=0.0)


class FakeRetriever(BaseRetriever):
    def __init__(self, chunks=(), error: str | None = None):
        self.chunks = list(chunks)
        self.error = error
        self.calls = []

    def retrieve(self, query, k=None, *, include=None, exclude=None):
        self.calls.append((query, k))
        self.filters = (include, exclude)
        if self.error:
            raise RetrievalError(self.error)
        return self.chunks


# --- the interface -----------------------------------------------------------


def test_a_subclass_only_has_to_implement_retrieve():
    fake = FakeRetriever([chunk("recipe", 1)])

    assert fake.retrieve("q") == [chunk("recipe", 1)]
    assert fake.status() == "ok"  # inherited default


def test_the_base_class_is_abstract():
    with pytest.raises(NotImplementedError):
        BaseRetriever().retrieve("q")


# --- recipe passages ---------------------------------------------------------


def test_recipe_passage_renders_the_datasets_json_lists():
    passage = recipe_to_passage(
        "No-Bake Nut Cookies",
        '["1 c. firmly packed brown sugar", "1/2 c. evaporated milk"]',
        '["Stir over medium heat.", "Drop by teaspoonfuls."]',
    )

    assert passage == (
        "Recipe: No-Bake Nut Cookies\n"
        "Ingredients: 1 c. firmly packed brown sugar; 1/2 c. evaporated milk\n"
        "Directions: Stir over medium heat. Drop by teaspoonfuls."
    )


def test_recipe_passage_keeps_text_that_is_not_json():
    passage = recipe_to_passage("Toast", "bread, butter", "")

    assert passage == "Recipe: Toast\nIngredients: bread, butter"


def test_full_link_adds_http_to_dataset_links():
    """Dataset links have no "http://", so the browser couldn't open them."""
    assert full_link("www.cookbooks.com/Recipe-Details.aspx?id=44874") == \
        "http://www.cookbooks.com/Recipe-Details.aspx?id=44874"
    assert full_link("https://example.com/pie") == "https://example.com/pie"  # already fine
    assert full_link("") is None  # no link: nothing to click
    assert full_link(None) is None


def test_blank_query_is_rejected_before_touching_the_database():
    retriever = PgVectorRecipeRetriever(session_factory=lambda: pytest.fail("queried"))

    with pytest.raises(RetrievalError, match="empty query"):
        retriever.retrieve("   ")


def test_k_comes_from_the_environment_and_is_at_least_one(monkeypatch):
    monkeypatch.setenv("RETRIEVAL_RECIPE_K", "7")
    assert PgVectorRecipeRetriever(lambda: None).k == 7

    monkeypatch.setenv("RETRIEVAL_RECIPE_K", "junk")
    assert PgVectorRecipeRetriever(lambda: None).k == 4

    assert PgVectorRecipeRetriever(lambda: None, k=-3).k == 1


def test_max_distance_is_off_unless_set(monkeypatch):
    monkeypatch.delenv("RETRIEVAL_MAX_DISTANCE", raising=False)
    assert PgVectorRecipeRetriever(lambda: None).max_distance is None

    monkeypatch.setenv("RETRIEVAL_MAX_DISTANCE", "0.5")
    assert PgVectorRecipeRetriever(lambda: None).max_distance == 0.5

    # 0.0 means "only exact matches", which is different from no cutoff.
    assert PgVectorRecipeRetriever(lambda: None, max_distance=0.0).max_distance == 0.0


# --- USDA FoodData Central ---------------------------------------------------


def test_usda_query_drops_question_words():
    assert usda_query("How much protein is in a roasted chicken breast?") == \
        "roasted chicken breast"


def test_usda_query_drops_meal_and_goal_words():
    """ "dinner" made USDA return baby food ("Babyfood, dinner, chicken and rice")."""
    assert usda_query("high-protein dinner with chicken and rice") == "chicken rice"


def test_usda_query_falls_back_when_nothing_survives():
    assert usda_query("what is it?") == "what is it?"


def test_food_passage_lists_the_headline_nutrients_per_100_g():
    passage = food_to_passage(ROAST_CHICKEN)

    assert passage == (
        "USDA FoodData Central: Chicken, broilers or fryers, breast, meat only, "
        "cooked, roasted (SR Legacy). Per 100 g: 165 kcal, 31 g protein, "
        "3.57 g fat, 0 g carbohydrate, 74 mg sodium."
    )


def test_food_passage_reads_atwater_energy_for_foundation_foods():
    food = {"description": "Kale, raw", "dataType": "Foundation", "foodNutrients": [
        {"nutrientId": 2047, "unitName": "KCAL", "value": 43.1},
    ]}

    assert "43.1 kcal" in food_to_passage(food)


def test_usda_retrieve_builds_chunks_with_links(monkeypatch):
    retriever = UsdaNutritionRetriever(api_key="k", k=2)
    seen = {}

    def fake_search(query, k):
        seen.update(query=query, k=k)
        return {"foods": [ROAST_CHICKEN]}

    monkeypatch.setattr(retriever, "_search", fake_search)
    [hit] = retriever.retrieve("How many calories in roasted chicken breast?")

    assert seen == {"query": "roasted chicken breast", "k": 5}  # 2 wanted + 3 spare
    assert hit.source == "usda"
    assert hit.source_id == 171477
    assert hit.link == "https://fdc.nal.usda.gov/food-details/171477/nutrients"
    assert "165 kcal" in hit.text


def _raise_from_urlopen(monkeypatch, exc):
    def urlopen(*args, **kwargs):
        raise exc
    monkeypatch.setattr("urllib.request.urlopen", urlopen)


def test_usda_rate_limit_is_a_retrieval_error_without_the_key(monkeypatch):
    secret = "sekrit-key-123"
    url = f"https://api.nal.usda.gov/fdc/v1/foods/search?api_key={secret}"
    _raise_from_urlopen(monkeypatch, urllib.error.HTTPError(url, 429, "Too Many", {}, io.BytesIO()))

    with pytest.raises(RetrievalError, match="rate limit") as info:
        UsdaNutritionRetriever(api_key=secret).retrieve("chicken")

    assert secret not in str(info.value)
    assert info.value.__cause__ is None  # the HTTPError (and its URL) is not chained


def test_usda_network_failure_is_a_retrieval_error(monkeypatch):
    _raise_from_urlopen(monkeypatch, urllib.error.URLError("no route to host"))

    with pytest.raises(RetrievalError, match="could not connect"):
        UsdaNutritionRetriever(api_key="k").retrieve("chicken")


def test_usda_bad_json_is_a_retrieval_error(monkeypatch):
    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **kw: Response(b"<html>"))

    with pytest.raises(RetrievalError, match="invalid JSON"):
        UsdaNutritionRetriever(api_key="k").retrieve("chicken")


def test_usda_status_warns_about_demo_key(monkeypatch):
    monkeypatch.delenv("FDC_API_KEY", raising=False)

    assert "DEMO_KEY" in UsdaNutritionRetriever().status()


def food(fdc_id, description):
    return {"fdcId": fdc_id, "description": description, "dataType": "SR Legacy", "foodNutrients": []}


def test_usda_looks_up_each_found_ingredient_on_its_own(monkeypatch):
    """Searching "chicken rice" together found baby food; one search each doesn't."""
    retriever = UsdaNutritionRetriever(api_key="k", k=3)
    searched = []
    results = {
        "chicken breast": [food(1, "Chicken, breast, roasted"), food(2, "Chicken, breast, fried")],
        "rice": [food(3, "Rice, white, cooked"), food(4, "Rice, brown, cooked")],
    }

    def fake_search(query, k):
        searched.append(query)
        return {"foods": results[query]}

    monkeypatch.setattr(retriever, "_search", fake_search)
    hits = retriever.retrieve("I'm craving a big high-protein dinner", include=["chicken breast", "rice"])

    assert searched == ["chicken breast", "rice"]
    assert [h.source_id for h in hits] == [1, 2, 3]  # 3 wanted: 2 from the first, 1 from the second


def test_usda_skips_foods_named_after_an_excluded_ingredient(monkeypatch):
    """Peanut allergy: no "Peanut butter cups", even though recipe filters don't apply to USDA."""
    retriever = UsdaNutritionRetriever(api_key="k", k=2)
    monkeypatch.setattr(retriever, "_search", lambda query, k: {"foods": [
        food(1, "Candies, peanut butter cups"), food(2, "Candies, milk chocolate"), food(3, "Peanuts, roasted"),
        food(4, "Cookies, sugar"),
    ]})

    hits = retriever.retrieve("dessert", exclude=["peanuts", "peanut butter"])

    assert [h.title for h in hits] == ["Candies, milk chocolate", "Cookies, sugar"]


def test_usda_skips_baby_food(monkeypatch):
    retriever = UsdaNutritionRetriever(api_key="k", k=2)
    monkeypatch.setattr(retriever, "_search", lambda query, k: {"foods": [
        food(1, "Babyfood, dinner, chicken and rice"), food(2, "Chicken, roasted"), food(3, "Rice, cooked"),
    ]})

    hits = retriever.retrieve("chicken and rice")

    assert [h.title for h in hits] == ["Chicken, roasted", "Rice, cooked"]


# --- composite ---------------------------------------------------------------


def test_composite_concatenates_sources_in_order_and_passes_k_to_each():
    recipes = FakeRetriever([chunk("recipe", 1), chunk("recipe", 2)])
    usda = FakeRetriever([chunk("usda", 9)])

    hits = CompositeRetriever([recipes, usda]).retrieve("q", 2)

    assert [(h.source, h.source_id) for h in hits] == [("recipe", 1), ("recipe", 2), ("usda", 9)]
    assert recipes.calls == usda.calls == [("q", 2)]


def test_composite_passes_ingredient_filters_to_every_source():
    recipes, usda = FakeRetriever(), FakeRetriever()

    CompositeRetriever([recipes, usda]).retrieve("q", include=["rice"], exclude=["garlic"])

    assert recipes.filters == usda.filters == (["rice"], ["garlic"])


def test_composite_survives_one_failing_source():
    composite = CompositeRetriever([
        FakeRetriever(error="database down"),
        FakeRetriever([chunk("usda", 9)]),
    ])

    assert [h.source_id for h in composite.retrieve("q")] == [9]
    assert "database down" in composite.status()


def test_composite_raises_when_every_source_fails():
    composite = CompositeRetriever([FakeRetriever(error="a"), FakeRetriever(error="b")])

    with pytest.raises(RetrievalError, match="Every retrieval source failed"):
        composite.retrieve("q")


# --- pgvector (needs Postgres) -----------------------------------------------


def one_hot(i: int) -> list[float]:
    v = [0.0] * DEFAULT_DIM
    v[i] = 1.0
    return v


class AxisEmbedder(BaseEmbedder):
    """Fake embedder: each query gets a simple, known vector, so we know which recipe is closest."""

    def __init__(self, axes: dict[str, int]):
        self.axes = axes

    @property
    def dim(self) -> int:
        return DEFAULT_DIM

    def embed_documents(self, texts):
        return [one_hot(self.axes[t]) for t in texts]


def add_recipe(session, title, vec, ingredients=("salt",)):
    from app.models.recipe import Recipe, RecipeEmbedding, RecipeMetadata

    recipe = Recipe(
        title=title, ingredients=json.dumps(list(ingredients)),
        directions='["Cook."]', link=f"example.com/{title}",
    )
    session.add(recipe)
    session.flush()
    session.add_all([
        RecipeEmbedding(recipe_id=recipe.id, embedding=vec),
        RecipeMetadata(recipe_id=recipe.id, canonical_ingredients=list(ingredients)),
    ])
    session.flush()
    return recipe


def pg_retriever(session, **kwargs):
    return PgVectorRecipeRetriever(
        session_factory=lambda: session,
        embedder=AxisEmbedder({"axis0": 0, "axis1": 1}),
        **kwargs,
    )


@pytest.mark.db
def test_nearest_recipe_comes_first(session):
    near = add_recipe(session, "Near", one_hot(0))
    far = add_recipe(session, "Far", one_hot(1))

    hits = pg_retriever(session).retrieve("axis0")

    assert [h.source_id for h in hits] == [near.id, far.id]
    assert hits[0].score == pytest.approx(0.0)
    assert hits[0].text.startswith("Recipe: Near\nIngredients: salt")
    assert hits[0].link == "http://example.com/Near"


@pytest.mark.db
def test_k_limits_the_results(session):
    for i in range(5):
        add_recipe(session, f"R{i}", one_hot(i))

    assert len(pg_retriever(session).retrieve("axis0", k=2)) == 2


@pytest.mark.db
def test_max_distance_drops_weak_matches(session):
    near = add_recipe(session, "Near", one_hot(0))
    add_recipe(session, "Orthogonal", one_hot(1))  # cosine distance 1.0

    hits = pg_retriever(session, max_distance=0.5).retrieve("axis0")

    assert [h.source_id for h in hits] == [near.id]


@pytest.mark.db
def test_ingredient_filter_combines_with_ranking(session):
    add_recipe(session, "Closer but no garlic", one_hot(0), ["onion"])
    best = add_recipe(session, "Best", one_hot(0), ["onion", "garlic"])
    worse = add_recipe(session, "Worse", one_hot(1), ["onion", "garlic"])

    hits = pg_retriever(session).retrieve("axis0", ingredients=["onion", "garlic"])

    assert [h.source_id for h in hits] == [best.id, worse.id]


@pytest.mark.db
def test_include_needs_every_ingredient(session):
    add_recipe(session, "Chicken only", one_hot(0), ["chicken"])
    both = add_recipe(session, "Chicken and rice", one_hot(1), ["chicken", "rice"])

    hits = pg_retriever(session).retrieve("axis0", include=["chicken", "rice"])

    assert [h.source_id for h in hits] == [both.id]


@pytest.mark.db
def test_include_falls_back_to_any_when_nothing_has_all(session):
    chicken = add_recipe(session, "Chicken", one_hot(0), ["chicken"])
    rice = add_recipe(session, "Rice", one_hot(1), ["rice"])
    add_recipe(session, "Soup", one_hot(0), ["carrots"])

    hits = pg_retriever(session).retrieve("axis0", include=["chicken", "rice"])

    assert [h.source_id for h in hits] == [chicken.id, rice.id]


@pytest.mark.db
def test_exclude_leaves_out_recipes_with_any_of_them(session):
    add_recipe(session, "Garlic chicken", one_hot(0), ["chicken", "garlic"])
    add_recipe(session, "Chicken with garlic powder", one_hot(0), ["chicken", "garlic powder"])
    plain = add_recipe(session, "Plain chicken", one_hot(1), ["chicken"])

    hits = pg_retriever(session).retrieve("axis0", exclude=["garlic", "garlic powder"])

    assert [h.source_id for h in hits] == [plain.id]


@pytest.mark.db
def test_include_and_exclude_together(session):
    add_recipe(session, "Chicken, rice, garlic", one_hot(0), ["chicken", "rice", "garlic"])
    keep = add_recipe(session, "Chicken and rice", one_hot(1), ["chicken", "rice"])

    hits = pg_retriever(session).retrieve("axis0", include=["chicken", "rice"], exclude=["garlic"])

    assert [h.source_id for h in hits] == [keep.id]


@pytest.mark.db
def test_an_empty_table_returns_nothing(session):
    assert pg_retriever(session).retrieve("axis0") == []


# --- live USDA ---------------------------------------------------------------


@pytest.mark.live
@pytest.mark.skipif(not os.getenv("FDC_API_KEY"), reason="no FDC_API_KEY set")
def test_live_usda_search_returns_nutrition():
    hits = UsdaNutritionRetriever(k=2).retrieve("How much protein in roasted chicken breast?")

    assert hits, "FDC returned no foods"
    assert "kcal" in hits[0].text
    assert "protein" in hits[0].text
