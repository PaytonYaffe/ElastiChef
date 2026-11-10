"""Nutrition breakdown for one recipe.

    GET /api/recipes/<id>/nutrition
        ->  {"recipe_id", "title", "estimated": true, "servings_estimate",
             "ingredients": [{"line", "ingredient", "usda_food", "usda_link", "grams",
                              "calories", "protein_g", "fat_g", "carbs_g",
                              "fiber_g", "sugars_g", "sodium_mg", "note"}],
             "totals": {...}, "per_serving": {...} | null, "unmatched": [lines]}

The first request for a recipe uses 1 Gemini request plus a USDA lookup for each
ingredient not seen before (cached); repeat requests are free. See app/rag/nutrition.py.
"""

from flask import Blueprint, current_app, jsonify
from flask_login import current_user
from sqlalchemy import select

from app.extensions import db
from app.models.recipe import Recipe
from app.rag import GenerationError, GeneratorUnavailable, RateLimited
from app.rag.nutrition import NutritionError, RecipeNotFound, get_nutrition_service

bp = Blueprint("nutrition", __name__, url_prefix="/api")


@bp.get("/recipes/<int:recipe_id>/nutrition")
def recipe_nutrition(recipe_id: int):
    # Someone else's private recipe looks the same as a missing one (like GET /api/recipes/<id>).
    user_id = current_user.id if current_user.is_authenticated else None
    visible = db.session.scalar(
        select(Recipe.id).where(Recipe.id == recipe_id, Recipe.visible_to(user_id)))
    if visible is None:
        return jsonify(error=f"No recipe with id {recipe_id}."), 404

    try:
        result = get_nutrition_service().breakdown(recipe_id)
    except RecipeNotFound:
        return jsonify(error=f"No recipe with id {recipe_id}."), 404
    except GeneratorUnavailable as exc:
        return jsonify(error=str(exc)), 503
    except RateLimited:
        return jsonify(error="The model is rate-limited right now. Try again shortly."), 429
    except (GenerationError, NutritionError):
        current_app.logger.exception("Nutrition breakdown failed for recipe %s", recipe_id)
        return jsonify(error="Couldn't work out this recipe's nutrition right now."), 502
    return jsonify(result.to_dict())
