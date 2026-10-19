"""Tests for the recipe CRUD endpoints in app/routes/recipes.py.

Needs the Postgres container (`docker compose up -d`); skips without it.
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.extensions import db
from app.models.recipe import Recipe, RecipeEmbedding, RecipeMetadata
from app.models.user import RecipeBook, User

pytestmark = pytest.mark.db

SOUP = {"title": "Soup", "ingredients": "onion, water", "directions": "Boil.", "link": "http://soup"}


def create(client, **overrides) -> dict:
    resp = client.post("/api/recipes", json={**SOUP, **overrides})
    assert resp.status_code == 201, resp.get_json()
    return resp.get_json()


def get(client, recipe_id: int):
    return client.get(f"/api/recipes/{recipe_id}")


# --- create ---

def test_create_returns_and_stores_recipe(client):
    body = create(client)
    assert body == {"id": body["id"], "owner_id": None, **SOUP}
    assert get(client, body["id"]).get_json() == body


def test_create_strips_whitespace_and_blank_link(client):
    body = create(client, title="  Soup  ", link="   ")
    assert body["title"] == "Soup"
    assert body["link"] is None


def test_create_without_link(client):
    body = create(client, link=None)
    assert body["link"] is None


@pytest.mark.parametrize("payload", [
    {"ingredients": "x", "directions": "y"},                    # missing title
    {**SOUP, "title": "   "},                                    # blank
    {**SOUP, "directions": 5},                                   # not a string
    {**SOUP, "link": 5},
    {**SOUP, "title": "x" * (Recipe.title.type.length + 1)},     # too long
    ["title"],                                                   # not an object
    "title",
])
def test_create_rejects_invalid_body(client, payload):
    resp = client.post("/api/recipes", json=payload)
    assert resp.status_code == 400
    assert "error" in resp.get_json()
    assert db.session.scalar(select(func.count()).select_from(Recipe)) == 0


def test_create_rejects_non_json(client):
    resp = client.post("/api/recipes", data="not json", content_type="text/plain")
    assert resp.status_code == 400


# --- read ---

def test_get_missing_recipe_is_404(client):
    resp = get(client, 999)
    assert resp.status_code == 404
    assert resp.get_json() == {"error": "Recipe 999 not found."}


def test_list_is_newest_first_and_paginated(client):
    ids = [create(client, title=f"Recipe {i}")["id"] for i in range(5)]
    body = client.get("/api/recipes?page=2&per_page=2").get_json()
    assert [r["id"] for r in body["recipes"]] == [ids[2], ids[1]]
    assert body["page"] == 2
    assert body["per_page"] == 2
    assert body["total"] == 5
    assert body["pages"] == 3


def test_list_page_past_end_is_empty(client):
    create(client)
    resp = client.get("/api/recipes?page=50")
    assert resp.status_code == 200
    assert resp.get_json()["recipes"] == []


def test_list_caps_per_page(client):
    assert client.get("/api/recipes?per_page=1000").get_json()["per_page"] == 100


def test_list_searches_title_and_ingredients_case_insensitively(client):
    by_title = create(client, title="Garlic Bread", ingredients="bread")["id"]
    by_ingredient = create(client, title="Pasta", ingredients="noodles, GARLIC")["id"]
    create(client, title="Salad", ingredients="lettuce")
    body = client.get("/api/recipes?q=garlic").get_json()
    assert sorted(r["id"] for r in body["recipes"]) == sorted([by_title, by_ingredient])
    assert body["total"] == 2


# --- update ---

def test_put_replaces_all_fields(client):
    recipe_id = create(client)["id"]
    new = {"title": "Stew", "ingredients": "beef", "directions": "Simmer.", "link": None}
    resp = client.put(f"/api/recipes/{recipe_id}", json=new)
    assert resp.status_code == 200
    assert get(client, recipe_id).get_json() == {"id": recipe_id, "owner_id": None, **new}


def test_put_requires_every_field_and_leaves_row_unchanged(client):
    original = create(client)
    resp = client.put(f"/api/recipes/{original['id']}", json={"title": "Stew"})
    assert resp.status_code == 400
    assert get(client, original["id"]).get_json() == original


def test_patch_changes_only_given_fields(client):
    original = create(client)
    resp = client.patch(f"/api/recipes/{original['id']}", json={"title": "Stew"})
    assert resp.status_code == 200
    assert get(client, original["id"]).get_json() == {**original, "title": "Stew"}


def test_patch_can_clear_link_alone(client):
    recipe_id = create(client)["id"]
    resp = client.patch(f"/api/recipes/{recipe_id}", json={"link": None})
    assert resp.status_code == 200
    assert get(client, recipe_id).get_json()["link"] is None


def test_patch_with_no_fields_is_400(client):
    recipe_id = create(client)["id"]
    assert client.patch(f"/api/recipes/{recipe_id}", json={}).status_code == 400


@pytest.mark.parametrize("method", ["put", "patch"])
def test_update_missing_recipe_is_404(client, method):
    resp = getattr(client, method)("/api/recipes/999", json=SOUP)
    assert resp.status_code == 404


# --- delete ---

def test_delete_removes_recipe(client):
    recipe_id = create(client)["id"]
    resp = client.delete(f"/api/recipes/{recipe_id}")
    assert resp.status_code == 204
    assert get(client, recipe_id).status_code == 404


def test_delete_removes_embedding_metadata_and_book_entries(client, session):
    recipe_id = create(client)["id"]
    user = User(username="cook", email="cook@example.com", password_hash="x")
    session.add(user)
    session.flush()
    session.add_all([
        RecipeEmbedding(recipe_id=recipe_id, embedding=[0.0] * 384),
        RecipeMetadata(recipe_id=recipe_id, canonical_ingredients=["onion"]),
        RecipeBook(user_id=user.id, recipe_id=recipe_id),
    ])
    session.commit()
    session.expunge_all()  # drop the child objects, as a fresh request would

    assert client.delete(f"/api/recipes/{recipe_id}").status_code == 204

    for model in (RecipeEmbedding, RecipeMetadata, RecipeBook):
        assert session.scalar(select(func.count()).select_from(model)) == 0
    assert session.scalar(select(func.count()).select_from(User)) == 1


def test_delete_missing_recipe_is_404(client):
    assert client.delete("/api/recipes/999").status_code == 404
