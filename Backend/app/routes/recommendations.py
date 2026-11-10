"""Recommendations from your saved recipes.

Needs login (guests count) and only uses the logged-in user's recipe book.

    GET /api/recommendations?k=5  ->  {"recipes": [{"id", "title", "link", "distance"}],
                                       "based_on": <number of saved recipes>}

The recipes closest to the average of your saved recipes, minus ones you
already saved and ones with the same name. They use no Gemini quota. See
app/memory.py. (Ingredients you avoid will be left out too, once preferences
said in chat are remembered.)
"""

from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user

from app.extensions import db
from app.memory import load_memory
from app.rag import PgVectorRecipeRetriever, RetrievalError
from app.routes._helpers import require_login

bp = Blueprint("recommendations", __name__, url_prefix="/api")
require_login(bp)

MAX_RECOMMENDATIONS = 20


@bp.get("/recommendations")
def recommendations():
    k = request.args.get("k", default=5, type=int)
    if k is None or not 1 <= k <= MAX_RECOMMENDATIONS:
        return jsonify(error=f"'k' must be a whole number from 1 to {MAX_RECOMMENDATIONS}."), 400

    memory = load_memory(current_user.id)
    if memory.taste_vector is None:
        return jsonify(recipes=[], based_on=0)  # nothing saved yet

    try:
        # Fetch extra: the dataset has many near-copies ("Baked Ziti" x 50), and we
        # skip any whose title matches a saved recipe or one already picked.
        hits = PgVectorRecipeRetriever(session_factory=lambda: db.session).retrieve_by_vector(
            memory.taste_vector, min(k * 10, 200), skip_ids=memory.saved_ids, user_id=current_user.id)
    except RetrievalError:
        current_app.logger.exception("Recommendations failed")
        return jsonify(error="Recommendations are unavailable right now."), 503

    seen = {_same_title(t) for t in memory.saved_titles}
    picked = []
    for h in hits:
        if _same_title(h.title) not in seen:
            seen.add(_same_title(h.title))
            picked.append({"id": h.source_id, "title": h.title, "link": h.link, "distance": round(h.score, 3)})
        if len(picked) == k:
            break
    return jsonify(recipes=picked, based_on=len(memory.saved_ids))


def _same_title(title: str) -> str:
    """"Baked Ziti-" and "baked ziti" count as the same recipe name."""
    return "".join(ch for ch in title.lower() if ch.isalnum())
