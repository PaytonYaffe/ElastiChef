"""POST /api/ask tests. The RAG pipeline is replaced with a fake, so no Gemini quota is used.

Needs the local Postgres database (skipped without it), for logins and goals.
"""

from __future__ import annotations

import pytest

from app.rag import GenerationError, RateLimited, RetrievedChunk
from app.rag.pipeline import Answer

pytestmark = pytest.mark.db

SOURCE = RetrievedChunk("recipe", 7, "Chicken And Rice", "Recipe: Chicken And Rice", 0.3,
                        "http://www.cookbooks.com/Recipe-Details.aspx?id=7")


@pytest.fixture
def fake_answer(monkeypatch):
    """Replaces the pipeline; records what /api/ask passed to it."""
    calls = []

    def fake(question, *, user_context=None, **kwargs):
        calls.append({"question": question, "user_context": user_context})
        return Answer(text="Try [1].", sources=[SOURCE], include=["chicken", "rice"],
                      exclude=["garlic", "garlic powder"])

    monkeypatch.setattr("app.routes.llm.answer", fake)
    return calls


def test_logged_out_answer_has_no_goals(client, fake_answer):
    resp = client.post("/api/ask", json={"question": "chicken and rice but no garlic"})

    assert resp.status_code == 200
    body = resp.get_json()
    assert body["answer"] == "Try."   # "[1]" is stripped: recipes come back as JSON
    assert "sources" not in body   # the frontend gets recipe JSON instead of links
    assert body["ingredients"] == {"include": ["chicken", "rice"], "exclude": ["garlic", "garlic powder"]}
    assert body["goals_used"] == []
    assert fake_answer[0]["user_context"] is None


def test_logged_in_goals_are_passed_to_gemini(make_client, fake_answer):
    cook = make_client("cook")
    assert cook.put("/api/goals/protein", json={"value": 120}).status_code == 201
    assert cook.post("/api/goals/protein/progress", json={"amount": 70}).status_code == 200
    assert cook.put("/api/goals/calories", json={"value": 2000}).status_code == 201

    body = cook.post("/api/ask", json={"question": "dinner ideas"}).get_json()

    context = fake_answer[0]["user_context"]
    assert "protein: target 120, 70 logged today, 50 left" in context
    assert "calories: target 2000, 0 logged today, 2000 left" in context
    assert [g["name"] for g in body["goals_used"]] == ["calories", "protein"]
    assert body["goals_used"][1]["progress"] == 70


def test_a_reached_goal_says_so(make_client, fake_answer):
    cook = make_client("cook")
    cook.put("/api/goals/protein", json={"value": 100})
    cook.post("/api/goals/protein/progress", json={"amount": 130})

    cook.post("/api/ask", json={"question": "snack?"})

    assert "protein: target 100, 130 logged today, goal reached" in fake_answer[0]["user_context"]


def test_a_user_only_sees_their_own_goals(make_client, fake_answer):
    make_client("alice").put("/api/goals/protein", json={"value": 150})
    bob = make_client("bob")

    body = bob.post("/api/ask", json={"question": "dinner?"}).get_json()

    assert body["goals_used"] == []
    assert fake_answer[0]["user_context"] is None


def test_empty_question_is_rejected_before_the_pipeline(client, fake_answer):
    resp = client.post("/api/ask", json={"question": "   "})

    assert resp.status_code == 400
    assert fake_answer == []


# --- recipe cards for the frontend (RecipeCard) ---------------------------------


def _recipe(session, title, owner_id=None):
    from app.models.recipe import Recipe

    recipe = Recipe(title=title, ingredients='["2 c. rice", "1 lb. chicken"]',
                    directions='["Cook rice.", "Add chicken."]', link="www.example.com/r",
                    owner_id=owner_id)
    session.add(recipe)
    session.commit()
    return recipe.id


def _answer_with(monkeypatch, ids, usda_after=None):
    """Fake pipeline whose passages are these recipes (plus a USDA food after `usda_after` of them)."""
    sources = [RetrievedChunk("recipe", rid, f"R{rid}", "text", 0.3) for rid in ids]
    if usda_after is not None:
        sources.insert(usda_after, RetrievedChunk("usda", 171477, "Chicken breast", "USDA...", 800.0))
    calls = []

    def fake(question, **kw):
        calls.append(kw)
        return Answer(text="Try these.", sources=sources)

    monkeypatch.setattr("app.routes.llm.answer", fake)
    return calls


class _Nutrition:
    """Fake nutrition service. `fail` = recipe ids whose breakdown raises (e.g. Gemini busy)."""

    def __init__(self, fail=()):
        self.asked, self.fail = [], set(fail)

    def breakdown(self, recipe_id):
        from app.rag.nutrition import NutritionBreakdown

        self.asked.append(recipe_id)
        if recipe_id in self.fail:
            raise GenerationError("overloaded")
        return NutritionBreakdown(recipe_id=recipe_id, title="x", servings_estimate=4,
                                  totals={"calories": 2000, "protein_g": 160.0, "fat_g": 80.0, "carbs_g": 120.0},
                                  per_serving={"calories": 500, "protein_g": 40.0, "fat_g": 20.0, "carbs_g": 30.0})


def test_top_three_recipes_come_back_as_json_with_nutrition(client, session, monkeypatch):
    ids = [_recipe(session, f"Recipe {i}") for i in range(3)]
    calls = _answer_with(monkeypatch, ids)
    nutrition = _Nutrition()
    monkeypatch.setattr("app.routes.llm.get_nutrition_service", lambda: nutrition)

    body = client.post("/api/ask", json={"question": "I want eggs"}).get_json()

    assert calls[0]["k"] == 3   # the pipeline is asked for 3 recipes
    cards = body["recipes"]
    assert [c["id"] for c in cards] == ids
    assert [c["n"] for c in cards] == [1, 2, 3]   # [1] in the answer = first recipe
    top = cards[0]
    assert top["title"] == "Recipe 0"
    assert top["ingredients"] == ["2 c. rice", "1 lb. chicken"]
    assert top["directions"] == ["Cook rice.", "Add chicken."]
    assert top["link"] == "http://www.example.com/r"
    assert (top["calories"], top["protein"], top["servings"]) == (500, 40.0, 4)  # per serving
    assert (top["carbs"], top["fat"]) == (30.0, 20.0)   # per serving, for the macro pie chart
    assert top["nutrition"] == {"estimated": True, "servings_estimate": 4,
                                "per_serving": {"calories": 500, "protein_g": 40.0, "fat_g": 20.0, "carbs_g": 30.0},
                                "totals": {"calories": 2000, "protein_g": 160.0, "fat_g": 80.0, "carbs_g": 120.0}}
    assert top["description"] is None and top["category"] is None
    assert all(c["nutrition"] is not None for c in cards)
    assert sorted(nutrition.asked) == sorted(ids)   # every card gets nutrition
    assert "sources" not in body


def test_at_most_three_recipes_and_no_usda_entries(client, session, monkeypatch):
    ids = [_recipe(session, f"Recipe {i}") for i in range(4)]
    _answer_with(monkeypatch, ids, usda_after=2)   # passages: R0, R1, USDA, R2, R3
    monkeypatch.setattr("app.routes.llm.get_nutrition_service", lambda: _Nutrition())

    cards = client.post("/api/ask", json={"question": "q"}).get_json()["recipes"]

    assert [c["id"] for c in cards] == ids[:3]
    assert [c["n"] for c in cards] == [1, 2, 4]   # numbers still match the answer's citations


def test_one_busy_nutrition_call_only_blanks_that_recipe(client, session, monkeypatch):
    ids = [_recipe(session, f"Recipe {i}") for i in range(3)]
    _answer_with(monkeypatch, ids)
    monkeypatch.setattr("app.routes.llm.get_nutrition_service", lambda: _Nutrition(fail=[ids[1]]))

    resp = client.post("/api/ask", json={"question": "q"})

    assert resp.status_code == 200
    first, busy, third = resp.get_json()["recipes"]
    assert first["nutrition"] is not None and third["nutrition"] is not None
    assert busy["nutrition"] is None and busy["calories"] is None and busy["servings"] is None
    assert busy["carbs"] is None and busy["fat"] is None
    assert busy["ingredients"] == ["2 c. rice", "1 lb. chicken"]   # the recipe itself is still there


def test_busy_gemini_still_returns_the_recipes(client, session, monkeypatch):
    rid = _recipe(session, "Chicken Rice")
    _answer_with(monkeypatch, [rid])
    monkeypatch.setattr("app.routes.llm.get_nutrition_service", lambda: _Nutrition(fail=[rid]))

    resp = client.post("/api/ask", json={"question": "chicken"})

    assert resp.status_code == 200
    card = resp.get_json()["recipes"][0]
    assert card["title"] == "Chicken Rice" and card["calories"] is None and card["nutrition"] is None


def test_cards_never_include_someone_elses_private_recipe(make_client, session, monkeypatch):
    alice, bob = make_client("alice"), make_client("bob")
    secret = _recipe(session, "Alice's Secret", owner_id=alice.user_id)
    _answer_with(monkeypatch, [secret])
    monkeypatch.setattr("app.routes.llm.get_nutrition_service", lambda: _Nutrition())

    assert bob.post("/api/ask", json={"question": "q"}).get_json()["recipes"] == []
    assert [c["id"] for c in alice.post("/api/ask", json={"question": "q"}).get_json()["recipes"]] == [secret]


def test_citations_are_removed_but_other_brackets_stay():
    from app.routes.llm import _without_citations

    text = "* **Eggs Benedict:** poach the eggs [1].\nOr try omelets [2, 3] (serves [two])."

    assert _without_citations(text) == "* **Eggs Benedict:** poach the eggs.\nOr try omelets (serves [two])."


def test_rate_limit_is_a_429(client, monkeypatch):
    def limited(question, **kwargs):
        raise RateLimited("slow down")

    monkeypatch.setattr("app.routes.llm.answer", limited)

    assert client.post("/api/ask", json={"question": "chicken"}).status_code == 429
