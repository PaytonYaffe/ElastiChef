"""The logged-in user's recipe book: saved recipes, organised into folders.

Every route needs login and only touches the logged-in user's book; someone
else's folder answers 404, like a missing one.

  Folders
    GET    /api/recipe-book/folders                                 ->  {"folders": [folder, ...]}
    POST   /api/recipe-book/folders       {"name", "parent_id"?}    ->  201 folder
    PATCH  /api/recipe-book/folders/<id>  {"name"?, "parent_id"?}   ->  folder   rename and/or move
    DELETE /api/recipe-book/folders/<id>                            ->  204

  Saved recipes
    GET    /api/recipe-book               ?folder_id=<id>|none      ->  {"recipes": [saved, ...]}
    POST   /api/recipe-book               {"recipe_id", "folder_id"?}  ->  201 saved, or 200 if already there
    DELETE /api/recipe-book/<recipe_id>                             ->  204   unsave entirely
    DELETE /api/recipe-book/<recipe_id>/folders/<folder_id>         ->  204   take out of one folder

folder: {"id", "name", "parent_id", "created_at"}     parent_id null = top level
saved:  {...recipe fields, "folder_ids": [...], "saved_at"}

A saved recipe is either unfiled or in one or more folders, never both: filing
an unfiled recipe moves it into the folder, and taking it out of its last
folder leaves it saved but unfiled. Deleting a folder deletes its subfolders
too; recipes that were only in those folders stay saved, unfiled.
"""

from datetime import datetime

from flask import Blueprint, jsonify, request
from flask_login import current_user
from sqlalchemy import select
from sqlalchemy.orm import aliased
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models.recipe import Recipe
from app.models.user import RecipeBook, RecipeBookFolder
from app.routes._helpers import is_int, require_login

bp = Blueprint("recipe_book", __name__, url_prefix="/api/recipe-book")

MAX_FOLDER_NAME_CHARS = RecipeBookFolder.name.type.length
NAME_TAKEN = "There's already a folder with that name there."


require_login(bp)


# --- folders ---

def _folder(folder_id: int) -> RecipeBookFolder | None:
    """The folder, if it belongs to the current user."""
    folder = db.session.get(RecipeBookFolder, folder_id)
    return folder if folder is not None and folder.user_id == current_user.id else None


def _folder_not_found(folder_id):
    return jsonify(error=f"Folder {folder_id} not found."), 404


def _folder_dict(folder: RecipeBookFolder) -> dict:
    return {
        "id": folder.id,
        "name": folder.name,
        "parent_id": folder.parent_id,
        "created_at": folder.created_at.isoformat() if folder.created_at else None,
    }


def _validate_folder(body, *, partial: bool) -> tuple[dict, str | None]:
    """Pull `name` and `parent_id` out of `body`. Without `partial`, `name` is required."""
    if not isinstance(body, dict):
        return {}, "Request body must be a JSON object."
    fields = {}
    if "name" in body:
        name = body["name"]
        if not isinstance(name, str) or not name.strip():
            return {}, "'name' must be a non-empty string."
        if len(name.strip()) > MAX_FOLDER_NAME_CHARS:
            return {}, f"'name' must be at most {MAX_FOLDER_NAME_CHARS} characters."
        fields["name"] = name.strip()
    elif not partial:
        return {}, "'name' is required."
    if "parent_id" in body:
        parent_id = body["parent_id"]
        if parent_id is not None and not is_int(parent_id):
            return {}, "'parent_id' must be a folder id or null."
        fields["parent_id"] = parent_id
    if not fields:
        return {}, "Provide 'name', 'parent_id', or both."
    return fields, None


def _name_taken(name: str, parent_id: int | None, *, excluding: int | None = None) -> bool:
    stmt = select(RecipeBookFolder.id).where(
        RecipeBookFolder.user_id == current_user.id,
        RecipeBookFolder.name == name,
        RecipeBookFolder.parent_id.is_not_distinct_from(parent_id),  # matches null == null too
    )
    if excluding is not None:
        stmt = stmt.where(RecipeBookFolder.id != excluding)
    return db.session.scalar(stmt) is not None


def _is_inside(folder_id: int, ancestor_id: int) -> bool:
    """Whether folder_id is ancestor_id or somewhere beneath it."""
    current = folder_id
    while current is not None:
        if current == ancestor_id:
            return True
        current = db.session.get(RecipeBookFolder, current).parent_id
    return False


def _subtree_ids(folder_id: int) -> list[int]:
    """folder_id and every folder beneath it."""
    ids, frontier = [folder_id], [folder_id]
    while frontier:
        frontier = db.session.scalars(
            select(RecipeBookFolder.id).where(RecipeBookFolder.parent_id.in_(frontier))).all()
        ids.extend(frontier)
    return ids


def _commit_folder(folder: RecipeBookFolder, status: int):
    try:
        db.session.commit()
    except IntegrityError:
        # A same-named sibling appeared between our check and the commit.
        db.session.rollback()
        return jsonify(error=NAME_TAKEN), 409
    return jsonify(_folder_dict(folder)), status


@bp.get("/folders")
def list_folders():
    folders = db.session.scalars(
        select(RecipeBookFolder).where(RecipeBookFolder.user_id == current_user.id)
        .order_by(RecipeBookFolder.name, RecipeBookFolder.id)).all()
    return jsonify(folders=[_folder_dict(f) for f in folders])


@bp.post("/folders")
def create_folder():
    fields, error = _validate_folder(request.get_json(silent=True), partial=False)
    if error:
        return jsonify(error=error), 400
    parent_id = fields.get("parent_id")
    if parent_id is not None and _folder(parent_id) is None:
        return _folder_not_found(parent_id)
    if _name_taken(fields["name"], parent_id):
        return jsonify(error=NAME_TAKEN), 409

    folder = RecipeBookFolder(user_id=current_user.id, name=fields["name"], parent_id=parent_id)
    db.session.add(folder)
    return _commit_folder(folder, 201)


@bp.patch("/folders/<int:folder_id>")
def update_folder(folder_id: int):
    folder = _folder(folder_id)
    if folder is None:
        return _folder_not_found(folder_id)
    fields, error = _validate_folder(request.get_json(silent=True), partial=True)
    if error:
        return jsonify(error=error), 400

    name = fields.get("name", folder.name)
    parent_id = fields.get("parent_id", folder.parent_id)
    if parent_id is not None:
        if _folder(parent_id) is None:
            return _folder_not_found(parent_id)
        if _is_inside(parent_id, folder.id):
            return jsonify(error="A folder can't be moved inside itself."), 400
    if _name_taken(name, parent_id, excluding=folder.id):
        return jsonify(error=NAME_TAKEN), 409

    folder.name, folder.parent_id = name, parent_id
    return _commit_folder(folder, 200)


@bp.delete("/folders/<int:folder_id>")
def delete_folder(folder_id: int):
    folder = _folder(folder_id)
    if folder is None:
        return _folder_not_found(folder_id)

    # The database deletes the subfolders and every saved-recipe row in them
    # (ON DELETE CASCADE). Recipes with no other folder would then drop out of
    # the book entirely, so re-save those as unfiled.
    doomed = _subtree_ids(folder.id)
    in_doomed = set(db.session.scalars(select(RecipeBook.recipe_id).where(
        RecipeBook.user_id == current_user.id, RecipeBook.folder_id.in_(doomed))))
    elsewhere = set(db.session.scalars(select(RecipeBook.recipe_id).where(
        RecipeBook.user_id == current_user.id,
        RecipeBook.recipe_id.in_(in_doomed),
        RecipeBook.folder_id.not_in(doomed) | RecipeBook.folder_id.is_(None))))

    db.session.delete(folder)
    db.session.flush()
    db.session.add_all(RecipeBook(user_id=current_user.id, recipe_id=recipe_id)
                       for recipe_id in in_doomed - elsewhere)
    db.session.commit()
    return "", 204


# --- saved recipes ---

def _saved(rows_matching=None) -> list[dict]:
    """The current user's saved recipes, one entry per recipe, newest first.

    With `rows_matching` (a condition on RecipeBook rows), only recipes with a
    saved row that matches; each still lists all of its folders."""
    stmt = (
        select(Recipe, RecipeBook.folder_id, RecipeBook.added_at)
        .join(RecipeBook, RecipeBook.recipe_id == Recipe.id)
        # Saving already checks visibility; this keeps the book from ever
        # showing a recipe the user can't otherwise see.
        .where(RecipeBook.user_id == current_user.id, Recipe.visible_to(current_user.id))
    )
    if rows_matching is not None:
        # Aliased so the subquery doesn't correlate with the outer recipe_books
        # and drop the recipe's other folder rows.
        row = aliased(RecipeBook)
        stmt = stmt.where(Recipe.id.in_(select(row.recipe_id).where(
            row.user_id == current_user.id, rows_matching(row))))

    by_recipe: dict[int, dict] = {}
    for recipe, folder_id, added_at in db.session.execute(stmt):
        entry = by_recipe.setdefault(recipe.id, {"recipe": recipe, "folder_ids": [], "saved_at": added_at})
        if folder_id is not None:
            entry["folder_ids"].append(folder_id)
        if added_at and (entry["saved_at"] is None or added_at < entry["saved_at"]):
            entry["saved_at"] = added_at
    return sorted(by_recipe.values(), key=lambda e: (e["saved_at"] or datetime.min, e["recipe"].id), reverse=True)


def _saved_dict(entry: dict) -> dict:
    return {
        **entry["recipe"].to_dict(),
        "folder_ids": sorted(entry["folder_ids"]),
        "saved_at": entry["saved_at"].isoformat() if entry["saved_at"] else None,
    }


@bp.get("")
def list_saved():
    folder_param = request.args.get("folder_id")
    if folder_param is None:
        entries = _saved()
    elif folder_param == "none":
        entries = _saved(lambda row: row.folder_id.is_(None))
    else:
        # isdigit() alone accepts '²' and other Unicode digits that int() rejects
        if not (folder_param.isascii() and folder_param.isdigit()):
            return jsonify(error="'folder_id' must be a folder id or 'none'."), 400
        folder_id = int(folder_param)
        if _folder(folder_id) is None:
            return _folder_not_found(folder_id)
        entries = _saved(lambda row: row.folder_id == folder_id)
    return jsonify(recipes=[_saved_dict(e) for e in entries])


@bp.post("")
def save_recipe():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="Request body must be a JSON object."), 400
    recipe_id, folder_id = body.get("recipe_id"), body.get("folder_id")
    if not is_int(recipe_id):
        return jsonify(error="'recipe_id' must be a recipe id."), 400
    if folder_id is not None and not is_int(folder_id):
        return jsonify(error="'folder_id' must be a folder id or null."), 400

    # Someone else's private recipe looks missing, the same as in /api/recipes.
    visible = db.session.scalar(select(Recipe.id).where(
        Recipe.id == recipe_id, Recipe.visible_to(current_user.id)))
    if visible is None:
        return jsonify(error=f"Recipe {recipe_id} not found."), 404
    if folder_id is not None and _folder(folder_id) is None:
        return _folder_not_found(folder_id)

    rows = db.session.scalars(select(RecipeBook).where(
        RecipeBook.user_id == current_user.id, RecipeBook.recipe_id == recipe_id)).all()
    if folder_id is None:
        already = bool(rows)  # saved anywhere counts: unfiled is only for recipes in no folder
    else:
        already = any(row.folder_id == folder_id for row in rows)

    if not already:
        for row in rows:
            if row.folder_id is None:
                db.session.delete(row)  # filing it moves it out of "unfiled"
        db.session.flush()
        db.session.add(RecipeBook(user_id=current_user.id, recipe_id=recipe_id, folder_id=folder_id))
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()  # saved there by a simultaneous request; same outcome
            already = True

    return jsonify(_saved_dict(_saved(lambda row: row.recipe_id == recipe_id)[0])), 200 if already else 201


@bp.delete("/<int:recipe_id>")
def unsave_recipe(recipe_id: int):
    rows = db.session.scalars(select(RecipeBook).where(
        RecipeBook.user_id == current_user.id, RecipeBook.recipe_id == recipe_id)).all()
    if not rows:
        return jsonify(error=f"Recipe {recipe_id} isn't in your recipe book."), 404
    for row in rows:
        db.session.delete(row)
    db.session.commit()
    return "", 204


@bp.delete("/<int:recipe_id>/folders/<int:folder_id>")
def remove_from_folder(recipe_id: int, folder_id: int):
    rows = db.session.scalars(select(RecipeBook).where(
        RecipeBook.user_id == current_user.id, RecipeBook.recipe_id == recipe_id)).all()
    row = next((r for r in rows if r.folder_id == folder_id), None)
    if row is None:
        return jsonify(error=f"Recipe {recipe_id} isn't in folder {folder_id}."), 404

    db.session.delete(row)
    if len(rows) == 1:
        # Its last folder: keep it saved, unfiled.
        db.session.flush()
        db.session.add(RecipeBook(user_id=current_user.id, recipe_id=recipe_id))
    db.session.commit()
    return "", 204
