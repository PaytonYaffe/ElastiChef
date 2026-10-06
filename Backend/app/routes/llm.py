"""Question answering over recipes and USDA nutrition data.

    POST /api/ask   {"question": "..."}  ->  {"answer": "...", "sources": [...]}

Runs the full RAG pipeline (`app.rag.answer`): pgvector recipe search plus a
USDA FoodData Central lookup, then Gemini. `app.rag` loads torch and the Gemini
SDK on first use, not on import, so the app still starts on a machine without
them or without GEMINI_API_KEY; only this endpoint degrades.
"""

from flask import Blueprint, current_app, jsonify, request

from app.rag import (
    EmbeddingError,
    GenerationError,
    GeneratorUnavailable,
    RateLimited,
    RetrievalError,
    answer,
)

bp = Blueprint("llm", __name__, url_prefix="/api")

MAX_QUESTION_CHARS = 2000


@bp.post("/ask")
def ask():
    body = request.get_json(silent=True) or {}
    question = body.get("question")

    if not isinstance(question, str) or not question.strip():
        return jsonify(error="'question' must be a non-empty string."), 400
    question = question.strip()
    if len(question) > MAX_QUESTION_CHARS:
        return jsonify(error=f"'question' must be at most {MAX_QUESTION_CHARS} characters."), 400

    try:
        result = answer(question)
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
    return jsonify(answer=result.text, sources=sources)
