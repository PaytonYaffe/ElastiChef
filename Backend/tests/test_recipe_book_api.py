"""Tests for the recipe book endpoints in app/routes/recipe_book.py.

`cook` and `other` are clients logged in as two different users; `client` is
logged out (see conftest.py).

Needs the Postgres container (`docker compose up -d`); skips without it.
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.extensions import db
from app.models.recipe import Recipe
from app.models.user import RecipeBook

pytestmark = pytest.mark.db


@pytest.fixture
def cook(make_client):
    return make_client("cook")


@pytest.fixture
def other(make_client):
    return make_client("other")


@pytest.fixture
def recipe(session) -> int:
    """A shared catalog recipe anyone can save."""
    return add_shared(session, "Soup")


def add_shared(session, title: str) -> int:
    recipe = Recipe(title=title, ingredients="onion", directions="Boil.")
    session.add(recipe)
    session.commit()
    return recipe.id


def folder(client, name: str, parent_id: int | None = None) -> int:
    resp = client.post("/api/recipe-book/folders", json={"name": name, "parent_id": parent_id})
    assert resp.status_code == 201, resp.get_json()
    return resp.get_json()["id"]


def folders(client) -> dict[str, dict]:
    return {f["name"]: f for f in client.get("/api/recipe-book/folders").get_json()["folders"]}


def save(client, recipe_id: int, folder_id: int | None = None):
    return client.post("/api/recipe-book", json={"recipe_id": recipe_id, "folder_id": folder_id})


def saved(client, folder_id=None) -> dict[int, list[int]]:
    """{recipe id: its folder ids} for the book, or for one folder ('none' = unfiled)."""
    path = "/api/recipe-book" + (f"?folder_id={folder_id}" if folder_id is not None else "")
    resp = client.get(path)
    assert resp.status_code == 200, resp.get_json()
    return {r["id"]: r["folder_ids"] for r in resp.get_json()["recipes"]}


def row_count() -> int:
    return db.session.scalar(select(func.count()).select_from(RecipeBook))


# --- login ---

@pytest.mark.parametrize("method, path", [
    ("get", "/api/recipe-book"),
    ("post", "/api/recipe-book"),
    ("delete", "/api/recipe-book/1"),
    ("delete", "/api/recipe-book/1/folders/1"),
    ("get", "/api/recipe-book/folders"),
    ("post", "/api/recipe-book/folders"),
    ("patch", "/api/recipe-book/folders/1"),
    ("delete", "/api/recipe-book/folders/1"),
])
def test_every_route_requires_login(client, method, path):
    resp = getattr(client, method)(path, json={})
    assert resp.status_code == 401


# --- folders ---

def test_create_and_list_folders(cook):
    desserts = folder(cook, "Desserts")
    cakes = folder(cook, "Cakes", desserts)
    listed = folders(cook)
    assert listed["Desserts"]["parent_id"] is None
    assert listed["Cakes"]["parent_id"] == desserts
    assert listed["Cakes"]["id"] == cakes
    assert list(listed) == ["Cakes", "Desserts"]  # sorted by name


def test_folder_name_is_trimmed(cook):
    folder(cook, "  Weeknight  ")
    assert list(folders(cook)) == ["Weeknight"]


@pytest.mark.parametrize("body", [
    {}, {"name": ""}, {"name": "   "}, {"name": 5}, {"name": "x" * 513},
    {"name": "A", "parent_id": "1"}, {"name": "A", "parent_id": True}, ["name"],
])
def test_create_folder_rejects_invalid_body(cook, body):
    assert cook.post("/api/recipe-book/folders", json=body).status_code == 400


def test_create_folder_in_missing_parent_is_404(cook):
    resp = cook.post("/api/recipe-book/folders", json={"name": "A", "parent_id": 999})
    assert resp.status_code == 404


def test_duplicate_sibling_name_is_409(cook):
    desserts = folder(cook, "Desserts")
    folder(cook, "Cakes", desserts)
    assert cook.post("/api/recipe-book/folders", json={"name": "Desserts"}).status_code == 409
    assert cook.post("/api/recipe-book/folders", json={"name": "Cakes", "parent_id": desserts}).status_code == 409
    folder(cook, "Cakes")  # same name at a different level is fine


def test_users_only_see_their_own_folders(cook, other):
    folder(cook, "Mine")
    folder(other, "Mine")  # same name for a different user is fine
    folder(other, "Theirs")
    assert list(folders(cook)) == ["Mine"]


def test_cannot_use_or_change_others_folders(cook, other, recipe):
    theirs = folder(other, "Theirs")
    assert cook.post("/api/recipe-book/folders", json={"name": "A", "parent_id": theirs}).status_code == 404
    assert cook.patch(f"/api/recipe-book/folders/{theirs}", json={"name": "Mine now"}).status_code == 404
    assert cook.delete(f"/api/recipe-book/folders/{theirs}").status_code == 404
    assert save(cook, recipe, theirs).status_code == 404
    assert cook.get(f"/api/recipe-book?folder_id={theirs}").status_code == 404
    assert list(folders(other)) == ["Theirs"]


def test_rename_folder(cook):
    desserts = folder(cook, "Desserts")
    resp = cook.patch(f"/api/recipe-book/folders/{desserts}", json={"name": "Sweets"})
    assert resp.status_code == 200
    assert resp.get_json()["name"] == "Sweets"
    assert list(folders(cook)) == ["Sweets"]


def test_move_folder_and_back_to_top_level(cook):
    desserts, cakes = folder(cook, "Desserts"), folder(cook, "Cakes")
    assert cook.patch(f"/api/recipe-book/folders/{cakes}", json={"parent_id": desserts}).status_code == 200
    assert folders(cook)["Cakes"]["parent_id"] == desserts
    assert cook.patch(f"/api/recipe-book/folders/{cakes}", json={"parent_id": None}).status_code == 200
    assert folders(cook)["Cakes"]["parent_id"] is None


def test_folder_cannot_move_inside_itself(cook):
    a = folder(cook, "A")
    b = folder(cook, "B", a)
    c = folder(cook, "C", b)
    for target in (a, b, c):
        resp = cook.patch(f"/api/recipe-book/folders/{a}", json={"parent_id": target})
        assert resp.status_code == 400
    assert folders(cook)["A"]["parent_id"] is None


def test_rename_or_move_onto_existing_name_is_409(cook):
    desserts = folder(cook, "Desserts")
    folder(cook, "Cakes", desserts)
    cakes_top = folder(cook, "Cakes")
    sweets = folder(cook, "Sweets")
    assert cook.patch(f"/api/recipe-book/folders/{sweets}", json={"name": "Desserts"}).status_code == 409
    assert cook.patch(f"/api/recipe-book/folders/{cakes_top}", json={"parent_id": desserts}).status_code == 409


def test_patch_folder_needs_a_field(cook):
    desserts = folder(cook, "Desserts")
    assert cook.patch(f"/api/recipe-book/folders/{desserts}", json={}).status_code == 400


def test_delete_folder_deletes_subfolders(cook):
    desserts = folder(cook, "Desserts")
    cakes = folder(cook, "Cakes", desserts)
    folder(cook, "Pies", cakes)
    folder(cook, "Weeknight")
    assert cook.delete(f"/api/recipe-book/folders/{desserts}").status_code == 204
    assert list(folders(cook)) == ["Weeknight"]


def test_deleting_folder_keeps_its_recipes_saved(cook, session):
    only_in_doomed = add_shared(session, "Cake")
    also_elsewhere = add_shared(session, "Pie")
    desserts = folder(cook, "Desserts")
    cakes = folder(cook, "Cakes", desserts)
    quick = folder(cook, "Quick")
    save(cook, only_in_doomed, cakes)
    save(cook, also_elsewhere, cakes)
    save(cook, also_elsewhere, quick)

    assert cook.delete(f"/api/recipe-book/folders/{desserts}").status_code == 204

    assert saved(cook) == {only_in_doomed: [], also_elsewhere: [quick]}


# --- saving ---

def test_save_unfiled(cook, recipe):
    resp = save(cook, recipe)
    assert resp.status_code == 201
    body = resp.get_json()
    assert body["id"] == recipe
    assert body["title"] == "Soup"
    assert body["folder_ids"] == []
    assert body["saved_at"] is not None
    assert saved(cook) == {recipe: []}


def test_save_into_several_folders(cook, recipe):
    winter, quick = folder(cook, "Winter"), folder(cook, "Quick")
    assert save(cook, recipe, winter).status_code == 201
    resp = save(cook, recipe, quick)
    assert resp.status_code == 201
    assert resp.get_json()["folder_ids"] == sorted([winter, quick])
    assert saved(cook, winter) == {recipe: sorted([winter, quick])}
    assert saved(cook, quick) == {recipe: sorted([winter, quick])}


def test_filing_an_unfiled_recipe_moves_it(cook, recipe):
    winter = folder(cook, "Winter")
    save(cook, recipe)
    save(cook, recipe, winter)
    assert saved(cook, "none") == {}
    assert saved(cook) == {recipe: [winter]}
    assert row_count() == 1


def test_saving_again_is_harmless(cook, recipe):
    winter = folder(cook, "Winter")
    save(cook, recipe, winter)
    assert save(cook, recipe, winter).status_code == 200
    assert save(cook, recipe).status_code == 200  # already saved; doesn't add an unfiled copy
    assert saved(cook) == {recipe: [winter]}
    assert row_count() == 1


def test_own_private_recipe_can_be_saved(cook):
    mine = cook.post("/api/recipes", json={"title": "Mine", "ingredients": "x", "directions": "y"}).get_json()
    assert save(cook, mine["id"]).status_code == 201


def test_cannot_save_others_private_recipe(cook, other):
    theirs = other.post("/api/recipes", json={"title": "Theirs", "ingredients": "x", "directions": "y"}).get_json()
    resp = save(cook, theirs["id"])
    assert resp.status_code == 404  # looks missing, as in /api/recipes
    assert row_count() == 0


@pytest.mark.parametrize("body", [
    {}, {"recipe_id": "1"}, {"recipe_id": True}, {"recipe_id": 1, "folder_id": "2"}, ["recipe_id"],
])
def test_save_rejects_invalid_body(cook, body):
    assert cook.post("/api/recipe-book", json=body).status_code == 400


def test_save_missing_recipe_or_folder_is_404(cook, recipe):
    assert save(cook, 999).status_code == 404
    assert save(cook, recipe, 999).status_code == 404


# --- listing ---

def test_list_is_newest_first(cook, session):
    first, second = add_shared(session, "First"), add_shared(session, "Second")
    save(cook, first)
    save(cook, second)
    assert list(saved(cook)) == [second, first]


def test_list_filters_by_folder_and_unfiled(cook, session):
    a, b, c = (add_shared(session, t) for t in ("A", "B", "C"))
    winter = folder(cook, "Winter")
    sub = folder(cook, "Soups", winter)
    save(cook, a, winter)
    save(cook, b, sub)
    save(cook, c)
    assert saved(cook, winter) == {a: [winter]}  # only directly in it, not subfolders
    assert saved(cook, sub) == {b: [sub]}
    assert saved(cook, "none") == {c: []}
    assert set(saved(cook)) == {a, b, c}


def test_folder_list_shows_recipes_other_folders(cook, recipe):
    winter, soups = folder(cook, "Winter"), folder(cook, "Soups")
    save(cook, recipe, winter)
    save(cook, recipe, soups)
    assert saved(cook, winter) == {recipe: sorted([winter, soups])}


def test_list_rejects_bad_folder_param(cook):
    assert cook.get("/api/recipe-book?folder_id=abc").status_code == 400
    assert cook.get("/api/recipe-book?folder_id=\u00b2").status_code == 400  # isdigit() but not int()
    assert cook.get("/api/recipe-book?folder_id=999").status_code == 404


def test_users_only_see_their_own_book(cook, other, recipe):
    save(other, recipe)
    assert saved(cook) == {}


# --- removing ---

def test_unsave_removes_from_every_folder(cook, recipe):
    winter, quick = folder(cook, "Winter"), folder(cook, "Quick")
    save(cook, recipe, winter)
    save(cook, recipe, quick)
    assert cook.delete(f"/api/recipe-book/{recipe}").status_code == 204
    assert saved(cook) == {}
    assert cook.delete(f"/api/recipe-book/{recipe}").status_code == 404


def test_remove_from_one_folder(cook, recipe):
    winter, quick = folder(cook, "Winter"), folder(cook, "Quick")
    save(cook, recipe, winter)
    save(cook, recipe, quick)
    assert cook.delete(f"/api/recipe-book/{recipe}/folders/{winter}").status_code == 204
    assert saved(cook) == {recipe: [quick]}


def test_removing_from_last_folder_keeps_it_saved(cook, recipe):
    winter = folder(cook, "Winter")
    save(cook, recipe, winter)
    assert cook.delete(f"/api/recipe-book/{recipe}/folders/{winter}").status_code == 204
    assert saved(cook) == {recipe: []}


def test_remove_from_folder_it_isnt_in_is_404(cook, recipe):
    winter = folder(cook, "Winter")
    save(cook, recipe)
    assert cook.delete(f"/api/recipe-book/{recipe}/folders/{winter}").status_code == 404


def test_cannot_remove_from_others_book(cook, other, recipe):
    save(other, recipe)
    assert cook.delete(f"/api/recipe-book/{recipe}").status_code == 404
    assert saved(other) == {recipe: []}
