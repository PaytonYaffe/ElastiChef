"""Favorites and recommendations: built from the user's recipe book.

The RAG pipeline is replaced with a fake (no Gemini quota). Recipes get simple
one-hot vectors so which recipe is "closest" is known exactly.
Needs the local Postgres database (skipped without it).
"""

from __future__ import annotations

import pytest

from app.rag.embedder import DEFAULT_DIM
from app.rag.pipeline import Answer

pytestmark = pytest.mark.db


def one_hot(i: int) -> list[float]:
    v = [0.0] * DEFAULT_DIM
    v[i] = 1.0
    return v


def add_recipe(session, title, vec, ingredients, owner_id=None):
    from app.models.recipe import Recipe, RecipeEmbedding, RecipeMetadata

    recipe = Recipe(title=title, ingredients='["x"]', directions='["y"]', owner_id=owner_id)
    session.add(recipe)
    session.flush()
    session.add_all([RecipeEmbedding(recipe_id=recipe.id, embedding=vec),
                     RecipeMetadata(recipe_id=recipe.id, canonical_ingredients=list(ingredients))])
    session.commit()
    return recipe.id


def save(client, recipe_id):
    resp = client.post("/api/recipe-book", json={"recipe_id": recipe_id})
    assert resp.status_code in (200, 201), resp.get_json()


@pytest.fixture
def pipeline(monkeypatch):
    """Fake answer(): records what /api/ask passed in."""
    calls = []

    def fake(question, **kwargs):
        calls.append({"question": question, **kwargs})
        return Answer(text="ok")

    monkeypatch.setattr("app.routes.llm.answer", fake)
    return calls


# --- favorites in chat ----------------------------------------------------------


def test_saved_recipes_shape_open_questions(make_client, session, pipeline):
    cook = make_client("cook")
    save(cook, add_recipe(session, "Saved Pasta", one_hot(0), ["pasta"]))

    body = cook.post("/api/ask", json={"question": "what's for dinner?"}).get_json()

    call = pipeline[-1]
    assert call["taste_vector"][0] == pytest.approx(1.0)  # the saved recipe's direction
    assert call["user_id"] == cook.user_id
    assert "Saved favorite recipes include: Saved Pasta" in call["user_context"]
    assert body["memory"] == {"used_favorites": True}


def test_no_saved_recipes_no_taste(make_client, pipeline):
    body = make_client("cook").post("/api/ask", json={"question": "dinner?"}).get_json()

    assert pipeline[-1]["taste_vector"] is None
    assert body["memory"] == {"used_favorites": False}


def test_users_do_not_share_favorites(make_client, session, pipeline):
    alice, bob = make_client("alice"), make_client("bob")
    save(alice, add_recipe(session, "Alice's Pasta", one_hot(0), ["pasta"]))

    bob.post("/api/ask", json={"question": "dinner?"})

    assert pipeline[-1]["taste_vector"] is None


# --- /api/recommendations -----------------------------------------------------------


def test_recommendations_are_like_saved_recipes(make_client, session):
    cook = make_client("cook")
    saved = add_recipe(session, "Saved Pasta", one_hot(0), ["pasta"])
    similar = add_recipe(session, "Similar Pasta", one_hot(0), ["pasta", "basil"])
    add_recipe(session, "Unrelated Soup", one_hot(1), ["carrots"])
    save(cook, saved)

    body = cook.get("/api/recommendations?k=2").get_json()

    assert [r["id"] for r in body["recipes"]][0] == similar   # closest, and not the saved one
    assert saved not in [r["id"] for r in body["recipes"]]
    assert body["based_on"] == 1


def test_recommendations_skip_copies_of_the_same_recipe_name(make_client, session):
    """The dataset has many "Baked Ziti"s; recommending five of them isn't useful."""
    cook = make_client("cook")
    save(cook, add_recipe(session, "Baked Ziti", one_hot(0), ["pasta"]))
    add_recipe(session, "Baked Ziti", one_hot(0), ["pasta"])
    add_recipe(session, "baked ziti-", one_hot(0), ["pasta"])
    lasagna = add_recipe(session, "Lasagna", one_hot(0), ["pasta"])
    soup = add_recipe(session, "Minestrone", one_hot(1), ["pasta", "beans"])

    ids = [r["id"] for r in cook.get("/api/recommendations?k=2").get_json()["recipes"]]

    assert ids == [lasagna, soup]


def test_recommendations_never_show_someone_elses_private_recipe(make_client, session):
    alice, bob = make_client("alice"), make_client("bob")
    save(bob, add_recipe(session, "Bob's Saved Pasta", one_hot(0), ["pasta"]))
    secret = add_recipe(session, "Alice's Secret Pasta", one_hot(0), ["pasta"], owner_id=alice.user_id)

    ids = [r["id"] for r in bob.get("/api/recommendations?k=5").get_json()["recipes"]]

    assert secret not in ids


def test_guests_get_recommendations_too(client, session):
    assert client.post("/api/auth/guest", json={}).status_code == 201
    save(client, add_recipe(session, "Saved Pasta", one_hot(0), ["pasta"]))
    other = add_recipe(session, "Other Pasta", one_hot(0), ["pasta"])

    assert [r["id"] for r in client.get("/api/recommendations").get_json()["recipes"]] == [other]


def test_recommendations_without_saved_recipes(make_client):
    assert make_client("cook").get("/api/recommendations").get_json() == {"recipes": [], "based_on": 0}


def test_recommendations_bad_k(make_client):
    assert make_client("cook").get("/api/recommendations?k=0").status_code == 400


def test_recommendations_need_login(client):
    assert client.get("/api/recommendations").status_code == 401
