"""Tests for the recipe CRUD endpoints in app/routes/recipes.py.

`client` is logged out; `cook` and `other` are clients logged in as two
different users (see `make_client` in conftest.py).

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


@pytest.fixture
def cook(make_client):
    return make_client("cook")


@pytest.fixture
def other(make_client):
    return make_client("other")


def create(client, **overrides) -> dict:
    resp = client.post("/api/recipes", json={**SOUP, **overrides})
    assert resp.status_code == 201, resp.get_json()
    return resp.get_json()


def add_shared(session, title: str = "Catalog soup") -> int:
    """A catalog recipe with no owner, the way the data loader adds them."""
    recipe = Recipe(title=title, ingredients="onion", directions="Boil.")
    session.add(recipe)
    session.commit()
    return recipe.id


def get(client, recipe_id: int):
    return client.get(f"/api/recipes/{recipe_id}")


def count(model) -> int:
    return db.session.scalar(select(func.count()).select_from(model))


# --- create ---

def test_create_returns_and_stores_recipe(cook):
    body = create(cook)
    assert body == {"id": body["id"], "owner_id": cook.user_id, **SOUP}
    assert get(cook, body["id"]).get_json() == body


def test_create_strips_whitespace_and_blank_link(cook):
    body = create(cook, title="  Soup  ", link="   ")
    assert body["title"] == "Soup"
    assert body["link"] is None


def test_create_without_link(cook):
    body = create(cook, link=None)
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
def test_create_rejects_invalid_body(cook, payload):
    resp = cook.post("/api/recipes", json=payload)
    assert resp.status_code == 400
    assert "error" in resp.get_json()
    assert count(Recipe) == 0


def test_create_rejects_non_json(cook):
    resp = cook.post("/api/recipes", data="not json", content_type="text/plain")
    assert resp.status_code == 400


# --- read ---

def test_get_missing_recipe_is_404(cook):
    resp = get(cook, 999)
    assert resp.status_code == 404
    assert resp.get_json() == {"error": "Recipe 999 not found."}


def test_list_is_newest_first_and_paginated(cook):
    ids = [create(cook, title=f"Recipe {i}")["id"] for i in range(5)]
    body = cook.get("/api/recipes?page=2&per_page=2").get_json()
    assert [r["id"] for r in body["recipes"]] == [ids[2], ids[1]]
    assert body["page"] == 2
    assert body["per_page"] == 2
    assert body["total"] == 5
    assert body["pages"] == 3


def test_list_page_past_end_is_empty(cook):
    create(cook)
    resp = cook.get("/api/recipes?page=50")
    assert resp.status_code == 200
    assert resp.get_json()["recipes"] == []


def test_list_caps_per_page(client):
    assert client.get("/api/recipes?per_page=1000").get_json()["per_page"] == 100


def test_list_searches_title_and_ingredients_case_insensitively(cook):
    by_title = create(cook, title="Garlic Bread", ingredients="bread")["id"]
    by_ingredient = create(cook, title="Pasta", ingredients="noodles, GARLIC")["id"]
    create(cook, title="Salad", ingredients="lettuce")
    body = cook.get("/api/recipes?q=garlic").get_json()
    assert sorted(r["id"] for r in body["recipes"]) == sorted([by_title, by_ingredient])
    assert body["total"] == 2


# --- update ---

def test_put_replaces_all_fields(cook):
    recipe_id = create(cook)["id"]
    new = {"title": "Stew", "ingredients": "beef", "directions": "Simmer.", "link": None}
    resp = cook.put(f"/api/recipes/{recipe_id}", json=new)
    assert resp.status_code == 200
    assert get(cook, recipe_id).get_json() == {"id": recipe_id, "owner_id": cook.user_id, **new}


def test_put_requires_every_field_and_leaves_row_unchanged(cook):
    original = create(cook)
    resp = cook.put(f"/api/recipes/{original['id']}", json={"title": "Stew"})
    assert resp.status_code == 400
    assert get(cook, original["id"]).get_json() == original


def test_patch_changes_only_given_fields(cook):
    original = create(cook)
    resp = cook.patch(f"/api/recipes/{original['id']}", json={"title": "Stew"})
    assert resp.status_code == 200
    assert get(cook, original["id"]).get_json() == {**original, "title": "Stew"}


def test_patch_can_clear_link_alone(cook):
    recipe_id = create(cook)["id"]
    resp = cook.patch(f"/api/recipes/{recipe_id}", json={"link": None})
    assert resp.status_code == 200
    assert get(cook, recipe_id).get_json()["link"] is None


def test_patch_with_no_fields_is_400(cook):
    recipe_id = create(cook)["id"]
    assert cook.patch(f"/api/recipes/{recipe_id}", json={}).status_code == 400


@pytest.mark.parametrize("method", ["put", "patch"])
def test_update_missing_recipe_is_404(cook, method):
    resp = getattr(cook, method)("/api/recipes/999", json=SOUP)
    assert resp.status_code == 404


# --- delete ---

def test_delete_removes_recipe(cook):
    recipe_id = create(cook)["id"]
    resp = cook.delete(f"/api/recipes/{recipe_id}")
    assert resp.status_code == 204
    assert get(cook, recipe_id).status_code == 404


def test_delete_removes_embedding_metadata_and_book_entries(cook, session):
    recipe_id = create(cook)["id"]
    session.add_all([
        RecipeEmbedding(recipe_id=recipe_id, embedding=[0.0] * 384),
        RecipeMetadata(recipe_id=recipe_id, canonical_ingredients=["onion"]),
        RecipeBook(user_id=cook.user_id, recipe_id=recipe_id),
    ])
    session.commit()
    session.expunge_all()  # drop the child objects, as a fresh request would

    assert cook.delete(f"/api/recipes/{recipe_id}").status_code == 204

    for model in (RecipeEmbedding, RecipeMetadata, RecipeBook):
        assert count(model) == 0
    assert count(User) == 1


def test_delete_missing_recipe_is_404(cook):
    assert cook.delete("/api/recipes/999").status_code == 404


# --- ownership: logged out ---

@pytest.mark.parametrize("method, path", [
    ("post", "/api/recipes"),
    ("put", "/api/recipes/1"),
    ("patch", "/api/recipes/1"),
    ("delete", "/api/recipes/1"),
])
def test_writes_require_login(client, method, path):
    resp = getattr(client, method)(path, json=SOUP)
    assert resp.status_code == 401
    assert resp.get_json() == {"error": "Log in first."}
    assert count(Recipe) == 0


def test_logged_out_sees_only_shared_recipes(client, cook, session):
    shared = add_shared(session)
    private = create(cook)["id"]
    assert [r["id"] for r in client.get("/api/recipes").get_json()["recipes"]] == [shared]
    assert get(client, shared).status_code == 200
    assert get(client, private).status_code == 404


# --- ownership: logged in ---

def test_owner_comes_from_login_not_body(cook, other):
    body = create(cook, owner_id=other.user_id)
    assert body["owner_id"] == cook.user_id


def test_patch_cannot_change_owner(cook, other):
    recipe_id = create(cook)["id"]
    cook.patch(f"/api/recipes/{recipe_id}", json={"title": "Stew", "owner_id": other.user_id})
    assert get(cook, recipe_id).get_json()["owner_id"] == cook.user_id


def test_list_shows_shared_and_own_but_not_others(cook, other, session):
    shared = add_shared(session)
    mine = create(cook, title="Mine")["id"]
    create(other, title="Theirs")
    body = cook.get("/api/recipes").get_json()
    assert sorted(r["id"] for r in body["recipes"]) == sorted([shared, mine])
    assert body["total"] == 2


def test_search_does_not_match_others_recipes(cook, other):
    create(other, title="Secret garlic soup")
    assert cook.get("/api/recipes?q=garlic").get_json()["recipes"] == []


def test_others_recipe_looks_missing(cook, other):
    theirs = create(other)
    assert get(cook, theirs["id"]).status_code == 404


@pytest.mark.parametrize("method", ["put", "patch", "delete"])
def test_cannot_change_others_recipe(cook, other, method):
    theirs = create(other)
    resp = getattr(cook, method)(f"/api/recipes/{theirs['id']}", json={**SOUP, "title": "Mine now"})
    assert resp.status_code == 404  # same as missing, so ids don't reveal private recipes
    assert get(other, theirs["id"]).get_json() == theirs


@pytest.mark.parametrize("method", ["put", "patch", "delete"])
def test_cannot_change_shared_recipe(cook, session, method):
    shared = add_shared(session)
    resp = getattr(cook, method)(f"/api/recipes/{shared}", json={**SOUP, "title": "Mine now"})
    assert resp.status_code == 403
    assert get(cook, shared).get_json()["title"] == "Catalog soup"


def test_logging_out_hides_own_recipes(cook):
    recipe_id = create(cook)["id"]
    assert cook.post("/api/auth/logout").status_code == 204
    assert get(cook, recipe_id).status_code == 404


# --- mine=true ---

def test_mine_lists_only_own_recipes(cook, other, session):
    add_shared(session)
    mine = [create(cook, title=f"Mine {i}")["id"] for i in range(2)]
    create(other, title="Theirs")
    body = cook.get("/api/recipes?mine=true").get_json()
    assert [r["id"] for r in body["recipes"]] == mine[::-1]
    assert body["total"] == 2


def test_mine_combines_with_search_and_paging(cook):
    create(cook, title="Garlic soup")
    create(cook, title="Garlic bread")
    create(cook, title="Salad")
    body = cook.get("/api/recipes?mine=true&q=garlic&per_page=1").get_json()
    assert body["total"] == 2
    assert body["pages"] == 2


def test_mine_false_is_the_normal_list(cook, session):
    shared = add_shared(session)
    own = create(cook)["id"]
    ids = [r["id"] for r in cook.get("/api/recipes?mine=false").get_json()["recipes"]]
    assert sorted(ids) == sorted([shared, own])


def test_mine_requires_login(client):
    resp = client.get("/api/recipes?mine=true")
    assert resp.status_code == 401


def test_mine_rejects_other_values(cook):
    assert cook.get("/api/recipes?mine=yes").status_code == 400
