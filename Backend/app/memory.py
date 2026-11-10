"""What the chatbot knows about a logged-in user (guests included).

  * Favorites: the recipes in their recipe book. Their average vector is the
    user's "taste", used to steer open-ended questions and /api/recommendations.

Coming later:
  * Preferences said in chat ("I'm allergic to nuts", "I hate mushrooms"),
    remembered across questions. Waiting on a table for them (Jacob); until
    then they're only applied to the question they're said in.
  * Eaten meals, once meal logging (/api/meals) exists: they can be added to
    the taste in `load_memory` the same way.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select, text

from app.extensions import db
from app.models.recipe import Recipe
from app.models.user import RecipeBook

MAX_FAVORITES_SHOWN = 5  # titles mentioned to Gemini


@dataclass
class Memory:
    saved_ids: list[int] = field(default_factory=list)
    saved_titles: list[str] = field(default_factory=list)
    favorite_titles: list[str] = field(default_factory=list)
    taste_vector: list[float] | None = None

    def context(self) -> str | None:
        """Plain text for Gemini, or None if there's nothing to say."""
        if not self.favorite_titles:
            return None
        return f"Remembered about this user:\n- Saved favorite recipes include: {'; '.join(self.favorite_titles)}"


def load_memory(user_id: int) -> Memory:
    memory = Memory()
    saved = db.session.execute(
        select(Recipe.id, Recipe.title).join(RecipeBook, RecipeBook.recipe_id == Recipe.id)
        .where(RecipeBook.user_id == user_id).order_by(RecipeBook.added_at.desc())).all()
    saved = list({row.id: row for row in saved}.values())  # once each, newest first
    memory.saved_ids = [row.id for row in saved]
    memory.saved_titles = [row.title for row in saved]
    memory.favorite_titles = memory.saved_titles[:MAX_FAVORITES_SHOWN]
    memory.taste_vector = taste_vector(user_id) if saved else None
    return memory


def taste_vector(user_id: int) -> list[float] | None:
    """The average vector of the user's saved recipes, scaled to length 1."""
    raw = db.session.execute(text("""
        SELECT avg(e.embedding)::text FROM recipe_embeddings e
        JOIN recipe_books b ON b.recipe_id = e.recipe_id WHERE b.user_id = :user_id
    """), {"user_id": user_id}).scalar()
    if not raw:
        return None
    values = [float(x) for x in raw.strip("[]").split(",")]
    length = sum(v * v for v in values) ** 0.5
    return [v / length for v in values] if length else None
