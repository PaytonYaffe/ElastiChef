"""Recipe CRUD.

    GET    /api/recipes             ?page=1&per_page=20&q=garlic&mine=true  ->  {"recipes": [...], "page", "per_page", "total", "pages"}
    GET    /api/recipes/<id>        ->  {recipe}
    POST   /api/recipes             {"title", "ingredients", "directions", "link"?}  ->  201 {recipe}   login required
    PUT    /api/recipes/<id>        all three text fields, "link" optional         ->  {recipe}       owner only
    PATCH  /api/recipes/<id>        any subset of the fields                        ->  {recipe}       owner only
    DELETE /api/recipes/<id>        ->  204                                                          owner only

Two kinds of recipe:
  * shared (owner_id is null): the loaded catalog. Everyone can read them;
    nobody can change them through the API.
  * owned: created by a logged-in user. Only that user can see or change them.

Someone else's recipe answers 404, exactly like a missing one, so ids don't
reveal which private recipes exist. The owner always comes from the login
session, never from the request body.
"""

from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required
from sqlalchemy import or_, select

from app.extensions import db
from app.models.recipe import Recipe

bp = Blueprint("recipes", __name__, url_prefix="/api")

DEFAULT_PER_PAGE = 20
MAX_PER_PAGE = 100

# Mirrors the column width, so a long title is a 400 here rather than a
# database error on commit.
MAX_TITLE_CHARS = Recipe.title.type.length
FIELDS = ("title", "ingredients", "directions")


def _not_found(recipe_id: int):
    return jsonify(error=f"Recipe {recipe_id} not found."), 404


def _current_user_id() -> int | None:
    return current_user.id if current_user.is_authenticated else None


def _find(recipe_id: int) -> Recipe | None:
    """The recipe, if the current user may see it."""
    return db.session.scalar(
        select(Recipe).where(Recipe.id == recipe_id, Recipe.visible_to(_current_user_id())))


def _find_owned(recipe_id: int):
    """(recipe, None) if the current user owns it, else (None, error response)."""
    recipe = _find(recipe_id)
    if recipe is None:
        return None, _not_found(recipe_id)
    if recipe.owner_id != current_user.id:
        return None, (jsonify(error="Shared recipes can't be changed."), 403)
    return recipe, None


def _validate(body: dict, *, partial: bool) -> tuple[dict, str | None]:
    """Pull the recipe fields out of `body`.

    Returns (fields, error). With `partial`, missing fields are skipped, but
    at least one must be present; without it, all of FIELDS are required.
    `link` is always optional and may be null to clear it.
    """
    if not isinstance(body, dict):
        return {}, "Request body must be a JSON object."

    fields = {}
    for name in FIELDS:
        if name not in body:
            if partial:
                continue
            return {}, f"'{name}' is required."

        value = body[name]
        if not isinstance(value, str) or not value.strip():
            return {}, f"'{name}' must be a non-empty string."
        fields[name] = value.strip()

    if "link" in body:
        link = body["link"]
        if link is not None and not isinstance(link, str):
            return {}, "'link' must be a string or null."
        # A blank string clears the link the same way null does.
        fields["link"] = (link.strip() or None) if link is not None else None

    if not fields:
        return {}, f"Provide at least one of: {', '.join(FIELDS)}, link."
    if len(fields.get("title", "")) > MAX_TITLE_CHARS:
        return {}, f"'title' must be at most {MAX_TITLE_CHARS} characters."
    return fields, None


@bp.get("/recipes")
def list_recipes():
    page = request.args.get("page", 1, type=int)
    per_page = request.args.get("per_page", DEFAULT_PER_PAGE, type=int)
    q = request.args.get("q", "").strip()
    mine = request.args.get("mine", "false").lower()
    if mine not in ("true", "false"):
        return jsonify(error="'mine' must be true or false."), 400

    if mine == "true":
        if not current_user.is_authenticated:
            return jsonify(error="Log in first."), 401
        stmt = select(Recipe).where(Recipe.owner_id == current_user.id)
    else:
        stmt = select(Recipe).where(Recipe.visible_to(_current_user_id()))
    stmt = stmt.order_by(Recipe.id.desc())
    if q:
        stmt = stmt.where(or_(Recipe.title.ilike(f"%{q}%"), Recipe.ingredients.ilike(f"%{q}%")))

    # error_out=False: an out-of-range page is an empty list, not an HTML 404.
    result = db.paginate(stmt, page=page, per_page=per_page, max_per_page=MAX_PER_PAGE, error_out=False)
    return jsonify(
        recipes=[r.to_dict() for r in result.items],
        page=result.page,
        per_page=result.per_page,
        total=result.total,
        pages=result.pages,
    )


@bp.get("/recipes/<int:recipe_id>")
def get_recipe(recipe_id: int):
    recipe = _find(recipe_id)
    if recipe is None:
        return _not_found(recipe_id)
    return jsonify(recipe.to_dict())


@bp.post("/recipes")
@login_required
def create_recipe():
    body = request.get_json(silent=True) or {}
    fields, error = _validate(body, partial=False)
    if error:
        return jsonify(error=error), 400

    recipe = Recipe(**fields, owner_id=current_user.id)
    db.session.add(recipe)
    db.session.commit()
    return jsonify(recipe.to_dict()), 201


@bp.route("/recipes/<int:recipe_id>", methods=["PUT", "PATCH"])
@login_required
def update_recipe(recipe_id: int):
    recipe, error = _find_owned(recipe_id)
    if error:
        return error

    body = request.get_json(silent=True) or {}
    fields, error = _validate(body, partial=request.method == "PATCH")
    if error:
        return jsonify(error=error), 400

    for name, value in fields.items():
        setattr(recipe, name, value)
    db.session.commit()
    return jsonify(recipe.to_dict())


@bp.delete("/recipes/<int:recipe_id>")
@login_required
def delete_recipe(recipe_id: int):
    recipe, error = _find_owned(recipe_id)
    if error:
        return error

    # Embeddings, metadata and recipe book entries go with it (ON DELETE CASCADE).
    db.session.delete(recipe)
    db.session.commit()
    return "", 204
