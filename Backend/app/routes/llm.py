"""Question answering over the recipe collection.

    POST /api/ask   {"question": "..."}  ->  {"answer": "...", "sources": [...]}

`app.rag` loads torch and the Gemini SDK on first use, not on import, so the
app still starts on a machine without them or without GEMINI_API_KEY; only this
endpoint degrades.
"""

import re

from flask import Blueprint, current_app, jsonify, request
from sqlalchemy import or_

from app.models.recipe import Recipe
from app.rag import GenerationError, GeneratorUnavailable, RateLimited, get_generator

bp = Blueprint("llm", __name__, url_prefix="/api")

MAX_QUESTION_CHARS = 2000
MAX_SOURCES = 5

# Words too common to narrow a recipe search. Anything under 3 letters is
# dropped as well.
_STOPWORDS = {
    "the", "and", "for", "with", "what", "how", "can", "you", "are", "was",
    "does", "make", "use", "have", "this", "that", "from", "into", "some",
    "any", "recipe", "recipes",
}


def _retrieve(question: str) -> list[Recipe]:
    """Stand-in for the retriever: keyword match on title and ingredients.

    Swap this for the pgvector search once `app/rag/retriever.py` lands. The
    return shape (a ranked list of recipes) should stay the same.
    """
    words = [
        w for w in re.findall(r"[a-z]+", question.lower())
        if len(w) >= 3 and w not in _STOPWORDS
    ]
    if not words:
        return []

    filters = []
    for w in words:
        filters.append(Recipe.title.ilike(f"%{w}%"))
        filters.append(Recipe.ingredients.ilike(f"%{w}%"))

    return (
        Recipe.query.filter(or_(*filters))
        .order_by(Recipe.created_at.desc())
        .limit(MAX_SOURCES)
        .all()
    )


def _as_chunk(recipe: Recipe) -> str:
    return (
        f"{recipe.title}\n"
        f"Ingredients:\n{recipe.ingredients}\n"
        f"Instructions:\n{recipe.instructions}"
    )


@bp.post("/ask")
def ask():
    body = request.get_json(silent=True) or {}
    question = body.get("question")

    if not isinstance(question, str) or not question.strip():
        return jsonify(error="'question' must be a non-empty string."), 400
    question = question.strip()
    if len(question) > MAX_QUESTION_CHARS:
        return jsonify(error=f"'question' must be at most {MAX_QUESTION_CHARS} characters."), 400

    recipes = _retrieve(question)

    try:
        answer = get_generator().generate(question, [_as_chunk(r) for r in recipes])
    except GeneratorUnavailable as exc:
        return jsonify(error=str(exc)), 503
    except RateLimited:
        return jsonify(error="The model is rate-limited right now. Try again shortly."), 429
    except GenerationError:
        # Upstream messages can be long and vendor-specific: log them, don't ship them.
        current_app.logger.exception("Generation failed for /api/ask")
        return jsonify(error="The model failed to produce an answer."), 502

    # Numbered to match the [1], [2] citations the generator is told to use.
    sources = [{"n": i, "id": r.id, "title": r.title} for i, r in enumerate(recipes, start=1)]
    return jsonify(answer=answer, sources=sources)
