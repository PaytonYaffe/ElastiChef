"""Question answering over recipes and USDA nutrition data.

    POST /api/ask   {"question": "..."}
        ->  {"answer": "...", "sources": [...],
             "recipes": [{"id", "title", "description", "category", "ingredients": [...],
                          "directions": [...], "link", "calories", "protein", "servings",
                          "nutrition_estimated"}],
             "ingredients": {"include": [...], "exclude": [...]},
             "goals_used": [goal, ...],
             "memory": {"used_favorites": bool}}

Runs the full RAG pipeline (`app.rag.answer`): ingredients named in the question
filter the recipes ("no garlic" leaves out garlic recipes), then pgvector recipe
search plus a USDA FoodData Central lookup, then Gemini. If the user is logged
in (guests too), it also uses what we know about them (app/memory.py): their
daily goals and their saved recipes' taste.

`app.rag` loads torch and the Gemini SDK on first use, not on import, so the
app still starts on a machine without them or without GEMINI_API_KEY; only this
endpoint degrades.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user
from sqlalchemy import select

from app.extensions import db
from app.memory import Memory, load_memory
from app.models.recipe import Recipe
from app.models.user import UserGoal
from app.rag import (
    EmbeddingError,
    GenerationError,
    GeneratorUnavailable,
    RateLimited,
    RetrievalError,
    answer,
)
from app.rag.nutrition import NutritionError, get_nutrition_service
from app.rag.retriever import _as_lines, full_link

bp = Blueprint("llm", __name__, url_prefix="/api")

MAX_QUESTION_CHARS = 2000
NUTRITION_FOR_TOP = 1  # recipes per answer that get calories/protein (1 Gemini request each)


def _todays_goals() -> list[dict]:
    """The logged-in user's goals with today's progress. Empty when logged out."""
    if not current_user.is_authenticated:
        return []
    today = datetime.now(ZoneInfo(current_app.config["GOAL_TIMEZONE"])).date()
    goals = db.session.scalars(
        select(UserGoal).where(UserGoal.user_id == current_user.id).order_by(UserGoal.goal_name))
    return [goal.to_dict(today) for goal in goals]


def _goals_context(goals: list[dict]) -> str | None:
    """Goals as plain text for Gemini, e.g. "- protein: target 120, 70 logged today, 50 left"."""
    if not goals:
        return None
    lines = ["Daily goals (progress so far today):"]
    for g in goals:
        left = g["value"] - g["progress"]
        status = f"{left} left" if left > 0 else "goal reached"
        lines.append(f"- {g['name']}: target {g['value']}, {g['progress']} logged today, {status}")
    return "\n".join(lines)


@bp.post("/ask")
def ask():
    body = request.get_json(silent=True) or {}
    question = body.get("question")

    if not isinstance(question, str) or not question.strip():
        return jsonify(error="'question' must be a non-empty string."), 400
    question = question.strip()
    if len(question) > MAX_QUESTION_CHARS:
        return jsonify(error=f"'question' must be at most {MAX_QUESTION_CHARS} characters."), 400

    goals = _todays_goals()
    memory = load_memory(current_user.id) if current_user.is_authenticated else Memory()
    context = "\n\n".join(p for p in (_goals_context(goals), memory.context()) if p) or None

    try:
        result = answer(question, user_context=context, taste_vector=memory.taste_vector,
                        user_id=current_user.id if current_user.is_authenticated else None)
    except (RetrievalError, EmbeddingError):
        # Database down, embedding model missing, or every source failed.
        current_app.logger.exception("Retrieval failed for /api/ask")
        return jsonify(error="Search is unavailable right now."), 503
    except GeneratorUnavailable as exc:
        return jsonify(error=str(exc)), 503
    except RateLimited:
        return jsonify(error="The model is rate-limited right now. Try again shortly."), 429
    except GenerationError:
        # Upstream messages can be long and vendor-specific: log them, don't ship them.
        current_app.logger.exception("Generation failed for /api/ask")
        return jsonify(error="The model failed to produce an answer."), 502

    # Numbered to match the [1], [2] citations the generator is told to use.
    sources = [
        {"n": i, "source": c.source, "id": c.source_id, "title": c.title, "link": c.link}
        for i, c in enumerate(result.sources, start=1)
    ]
    return jsonify(
        answer=result.text,
        sources=sources,
        recipes=_recipe_cards([c.source_id for c in result.sources if c.source == "recipe"]),
        ingredients={"include": result.include, "exclude": result.exclude},
        goals_used=goals,
        memory={"used_favorites": memory.taste_vector is not None},
    )


def _recipe_cards(recipe_ids: list[int]) -> list[dict]:
    """The recipes in the answer, shaped for the frontend's RecipeCard.

    Only the first (best match) gets calories/protein, from the nutrition
    breakdown: each costs 1 Gemini request. The rest have null numbers, which
    the card lets the user fill in before logging the meal.
    """
    if not recipe_ids:
        return []
    user_id = current_user.id if current_user.is_authenticated else None
    rows = {r.id: r for r in db.session.scalars(
        select(Recipe).where(Recipe.id.in_(recipe_ids), Recipe.visible_to(user_id)))}

    cards = []
    for i, recipe_id in enumerate(rid for rid in recipe_ids if rid in rows):
        recipe = rows[recipe_id]
        card = {
            "id": recipe.id,
            "title": recipe.title,
            "description": None,   # not in the dataset
            "category": None,      # not in the dataset
            "ingredients": _as_lines(recipe.ingredients),
            "directions": _as_lines(recipe.directions),
            "link": full_link(recipe.link),
            "calories": None,
            "protein": None,
            "servings": None,
            "nutrition_estimated": False,
        }
        if i < NUTRITION_FOR_TOP:
            card.update(_card_nutrition(recipe.id))
        cards.append(card)
    return cards


def _card_nutrition(recipe_id: int) -> dict:
    """Per-serving calories and protein for one recipe, or {} if it can't be worked out right now."""
    try:
        result = get_nutrition_service().breakdown(recipe_id)
    except (GenerationError, NutritionError):
        # Gemini busy or similar: the answer still goes out, with empty numbers.
        current_app.logger.warning("No nutrition for recipe %s in /api/ask", recipe_id, exc_info=True)
        return {}
    numbers = result.per_serving or result.totals   # no serving estimate: whole recipe, 1 serving
    return {
        "calories": numbers.get("calories"),
        "protein": numbers.get("protein_g"),
        "servings": result.servings_estimate or 1,
        "nutrition_estimated": True,
    }
