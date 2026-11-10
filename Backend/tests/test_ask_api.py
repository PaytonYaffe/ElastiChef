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
    assert body["answer"] == "Try [1]."
    assert body["sources"] == [{"n": 1, "source": "recipe", "id": 7, "title": "Chicken And Rice",
                                "link": "http://www.cookbooks.com/Recipe-Details.aspx?id=7"}]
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


def _answer_with(monkeypatch, ids):
    sources = [RetrievedChunk("recipe", rid, f"R{rid}", "text", 0.3) for rid in ids]
    monkeypatch.setattr("app.routes.llm.answer",
                        lambda question, **kw: Answer(text="Try these.", sources=sources))


class _Nutrition:
    def __init__(self, error=None):
        self.asked, self.error = [], error

    def breakdown(self, recipe_id):
        from app.rag.nutrition import NutritionBreakdown

        self.asked.append(recipe_id)
        if self.error:
            raise self.error
        return NutritionBreakdown(recipe_id=recipe_id, title="x", servings_estimate=4,
                                  totals={"calories": 2000, "protein_g": 160.0},
                                  per_serving={"calories": 500, "protein_g": 40.0})


def test_recipes_come_back_as_cards_with_nutrition_on_the_top_one(client, session, monkeypatch):
    first, second = _recipe(session, "Chicken Rice"), _recipe(session, "Rice Bowl")
    _answer_with(monkeypatch, [first, second])
    nutrition = _Nutrition()
    monkeypatch.setattr("app.routes.llm.get_nutrition_service", lambda: nutrition)

    cards = client.post("/api/ask", json={"question": "chicken and rice"}).get_json()["recipes"]

    assert [c["id"] for c in cards] == [first, second]
    top, other = cards
    assert top["title"] == "Chicken Rice"
    assert top["ingredients"] == ["2 c. rice", "1 lb. chicken"]
    assert top["directions"] == ["Cook rice.", "Add chicken."]
    assert top["link"] == "http://www.example.com/r"
    assert (top["calories"], top["protein"], top["servings"]) == (500, 40.0, 4)  # per serving
    assert top["nutrition_estimated"] is True
    assert top["description"] is None and top["category"] is None
    assert (other["calories"], other["protein"], other["nutrition_estimated"]) == (None, None, False)
    assert nutrition.asked == [first]  # 1 extra Gemini request, not one per card


def test_busy_gemini_still_returns_the_cards(client, session, monkeypatch):
    rid = _recipe(session, "Chicken Rice")
    _answer_with(monkeypatch, [rid])
    monkeypatch.setattr("app.routes.llm.get_nutrition_service",
                        lambda: _Nutrition(error=GenerationError("overloaded")))

    resp = client.post("/api/ask", json={"question": "chicken"})

    assert resp.status_code == 200
    card = resp.get_json()["recipes"][0]
    assert card["title"] == "Chicken Rice" and card["calories"] is None


def test_cards_never_include_someone_elses_private_recipe(make_client, session, monkeypatch):
    alice, bob = make_client("alice"), make_client("bob")
    secret = _recipe(session, "Alice's Secret", owner_id=alice.user_id)
    _answer_with(monkeypatch, [secret])
    monkeypatch.setattr("app.routes.llm.get_nutrition_service", lambda: _Nutrition())

    assert bob.post("/api/ask", json={"question": "q"}).get_json()["recipes"] == []
    assert [c["id"] for c in alice.post("/api/ask", json={"question": "q"}).get_json()["recipes"]] == [secret]


def test_rate_limit_is_a_429(client, monkeypatch):
    def limited(question, **kwargs):
        raise RateLimited("slow down")

    monkeypatch.setattr("app.routes.llm.answer", limited)

    assert client.post("/api/ask", json={"question": "chicken"}).status_code == 429
