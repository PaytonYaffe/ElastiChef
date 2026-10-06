"""Recipe CRUD.

    GET    /api/recipes             ?page=1&per_page=20&q=garlic  ->  {"recipes": [...], "page", "per_page", "total", "pages"}
    GET    /api/recipes/<id>        ->  {recipe}
    POST   /api/recipes             {"title", "ingredients", "instructions", "user_id"}  ->  201 {recipe}
    PUT    /api/recipes/<id>        all three text fields                                 ->  {recipe}
    PATCH  /api/recipes/<id>        any subset of the three text fields                   ->  {recipe}
    DELETE /api/recipes/<id>        ->  204

There is no auth yet, so POST takes `user_id` in the body. Once login lands,
replace that with the current user and check ownership on PUT/PATCH/DELETE.
"""

from flask import Blueprint, jsonify, request
from sqlalchemy import or_, select

from app.extensions import db
from app.models.recipe import Recipe
from app.models.user import User

bp = Blueprint("recipes", __name__, url_prefix="/api")

DEFAULT_PER_PAGE = 20
MAX_PER_PAGE = 100

# Mirrors the column width, so a long title is a 400 here rather than a
# database error on commit.
MAX_TITLE_CHARS = Recipe.title.type.length
FIELDS = ("title", "ingredients", "instructions")


def _not_found(recipe_id: int):
    return jsonify(error=f"Recipe {recipe_id} not found."), 404


def _validate(body: dict, *, partial: bool) -> tuple[dict, str | None]:
    """Pull the text fields out of `body`.

    Returns (fields, error). With `partial`, missing fields are skipped, but
    at least one must be present; without it, all are required.
    """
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

    if not fields:
        return {}, f"Provide at least one of: {', '.join(FIELDS)}."
    if len(fields.get("title", "")) > MAX_TITLE_CHARS:
        return {}, f"'title' must be at most {MAX_TITLE_CHARS} characters."
    return fields, None


@bp.get("/recipes")
def list_recipes():
    page = request.args.get("page", 1, type=int)
    per_page = request.args.get("per_page", DEFAULT_PER_PAGE, type=int)
    q = request.args.get("q", "").strip()

    stmt = select(Recipe).order_by(Recipe.created_at.desc(), Recipe.id.desc())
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
    recipe = db.session.get(Recipe, recipe_id)
    if recipe is None:
        return _not_found(recipe_id)
    return jsonify(recipe.to_dict())


@bp.post("/recipes")
def create_recipe():
    body = request.get_json(silent=True) or {}
    fields, error = _validate(body, partial=False)
    if error:
        return jsonify(error=error), 400

    # TODO(auth): take this from the logged-in user instead of the body.
    user_id = body.get("user_id")
    if not isinstance(user_id, int) or isinstance(user_id, bool):
        return jsonify(error="'user_id' must be an integer."), 400
    if db.session.get(User, user_id) is None:
        return jsonify(error=f"User {user_id} not found."), 400

    recipe = Recipe(user_id=user_id, **fields)
    db.session.add(recipe)
    db.session.commit()
    return jsonify(recipe.to_dict()), 201


@bp.route("/recipes/<int:recipe_id>", methods=["PUT", "PATCH"])
def update_recipe(recipe_id: int):
    recipe = db.session.get(Recipe, recipe_id)
    if recipe is None:
        return _not_found(recipe_id)

    body = request.get_json(silent=True) or {}
    fields, error = _validate(body, partial=request.method == "PATCH")
    if error:
        return jsonify(error=error), 400

    for name, value in fields.items():
        setattr(recipe, name, value)
    db.session.commit()
    return jsonify(recipe.to_dict())


@bp.delete("/recipes/<int:recipe_id>")
def delete_recipe(recipe_id: int):
    recipe = db.session.get(Recipe, recipe_id)
    if recipe is None:
        return _not_found(recipe_id)

    db.session.delete(recipe)
    db.session.commit()
    return "", 204
