"""Question answering over recipes and USDA nutrition data.

    POST /api/ask   {"question": "..."}
        ->  {"answer": "...",
             "recipes": [  # the top 3, best first; "n" = passage number (answer has no [n] citations)
                 {"n", "id", "title", "description", "category", "ingredients": [...],
                  "directions": [...], "link", "servings", "calories", "protein", "carbs", "fat",
                  "nutrition": {"estimated", "servings_estimate", "per_serving": {...},
                                "totals": {...}} | null}],
             "ingredients": {"include": [...], "exclude": [...]},
             "goals_used": [goal, ...],
             "memory": {"used_favorites": bool}}

Runs the full RAG pipeline (`app.rag.answer`): ingredients named in the question
filter the recipes ("no garlic" leaves out garlic recipes), then pgvector recipe
search plus a USDA FoodData Central lookup, then Gemini. If the user is logged
in (guests too), it also uses what we know about them (app/memory.py): their
daily goals and their saved recipes' taste.

The USDA facts help Gemini write the answer but aren't returned. Each recipe's
nutrition is estimated by app/rag/nutrition.py (1 Gemini request per recipe the
first time it's seen, all 3 at once); if that fails, the recipe comes back with
"nutrition": null and the answer still goes out.

`app.rag` loads torch and the Gemini SDK on first use, not on import, so the
app still starts on a machine without them or without GEMINI_API_KEY; only this
endpoint degrades.
"""

import re
from concurrent.futures import ThreadPoolExecutor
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
ANSWER_RECIPES = 3  # recipes per answer, each with its nutrition (1 Gemini request each, first time)

# Passage numbers like " [1]" or " [2, 3]". The recipes come back as JSON, so the
# answer text doesn't need them. Gemini is told not to cite; this catches any it still adds.
CITATION = re.compile(r"\s*\[\d+(?:\s*,\s*\d+)*\]")


def _without_citations(text: str) -> str:
    return CITATION.sub("", text)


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
                        user_id=current_user.id if current_user.is_authenticated else None,
                        k=ANSWER_RECIPES)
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

    # "n" is the recipe's passage number (its rank among everything Gemini was shown).
    numbered = [(n, c.source_id) for n, c in enumerate(result.sources, start=1) if c.source == "recipe"]
    return jsonify(
        answer=_without_citations(result.text),
        recipes=_recipe_cards(numbered[:ANSWER_RECIPES]),
        ingredients={"include": result.include, "exclude": result.exclude},
        goals_used=goals,
        memory={"used_favorites": memory.taste_vector is not None},
    )


def _recipe_cards(numbered: list[tuple[int, int]]) -> list[dict]:
    """The answer's recipes as JSON for the frontend (its RecipeCard), best first.

    Each has the card fields (calories/protein/carbs/fat per serving at the top level) plus
    a "nutrition" object with all nutrients, or null if it couldn't be worked out.
    """
    if not numbered:
        return []
    user_id = current_user.id if current_user.is_authenticated else None
    ids = [recipe_id for _, recipe_id in numbered]
    rows = {r.id: r for r in db.session.scalars(
        select(Recipe).where(Recipe.id.in_(ids), Recipe.visible_to(user_id)))}
    numbered = [(n, rid) for n, rid in numbered if rid in rows]   # never someone else's private recipe

    nutrition = _nutrition_for([rid for _, rid in numbered])
    cards = []
    for n, recipe_id in numbered:
        recipe = rows[recipe_id]
        card = {
            "n": n,
            "id": recipe.id,
            "title": recipe.title,
            "description": None,   # not in the dataset
            "category": None,      # not in the dataset
            "ingredients": _as_lines(recipe.ingredients),
            "directions": _as_lines(recipe.directions),
            "link": full_link(recipe.link),
            "servings": None,
            "calories": None,
            "protein": None,
            "carbs": None,
            "fat": None,
            "nutrition": None,
        }
        breakdown = nutrition.get(recipe_id)
        if breakdown is not None:
            per_serving = breakdown.per_serving or breakdown.totals   # unknown servings: whole recipe as 1
            card.update(
                servings=breakdown.servings_estimate or 1,
                calories=per_serving.get("calories"),
                protein=per_serving.get("protein_g"),
                carbs=per_serving.get("carbs_g"),
                fat=per_serving.get("fat_g"),
                nutrition={
                    "estimated": True,
                    "servings_estimate": breakdown.servings_estimate,
                    "per_serving": breakdown.per_serving,
                    "totals": breakdown.totals,
                },
            )
        cards.append(card)
    return cards


def _nutrition_for(recipe_ids: list[int]) -> dict:
    """Nutrition breakdowns for several recipes at once (in parallel, so ~1 wait, not 3).

    A recipe whose breakdown fails (e.g. Gemini busy) is just left out: its card
    gets "nutrition": null and the answer still goes out.
    """
    service = get_nutrition_service()

    def one(recipe_id):
        try:
            return recipe_id, service.breakdown(recipe_id), None
        except (GenerationError, NutritionError) as exc:
            return recipe_id, None, exc

    with ThreadPoolExecutor(max_workers=max(1, len(recipe_ids))) as pool:
        results = list(pool.map(one, recipe_ids))

    found = {}
    for recipe_id, breakdown, error in results:
        if error is not None:
            current_app.logger.warning("No nutrition for recipe %s in /api/ask: %s", recipe_id, error)
        else:
            found[recipe_id] = breakdown
    return found
