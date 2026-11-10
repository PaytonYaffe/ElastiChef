"""Pipeline: question -> find ingredients -> retrieve passages -> Gemini answer with sources."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .embedder import EmbeddingError
from .generator import BaseGenerator, get_generator
from .retriever import BaseRetriever, RetrievedChunk, get_retriever

if TYPE_CHECKING:
    from .ingredients import Extraction, IngredientExtractor

log = logging.getLogger(__name__)


@dataclass
class Answer:
    """The answer text plus the passages it used.

    Citation [1] in `text` is `sources[0]`, [2] is `sources[1]`, and so on.
    `include` / `exclude` are the ingredients found in the question.
    """

    text: str
    sources: list[RetrievedChunk] = field(default_factory=list)
    include: list[str] = field(default_factory=list)
    exclude: list[str] = field(default_factory=list)
    # Lasting preferences said in this question ("I'm allergic to nuts"), to remember.
    remember_avoid: list[str] = field(default_factory=list)
    remember_dislike: list[str] = field(default_factory=list)


def answer(
    question: str,
    *,
    retriever: BaseRetriever | None = None,
    generator: BaseGenerator | None = None,
    extractor: IngredientExtractor | None = None,
    user_context: str | None = None,
    always_exclude: list[str] | None = None,
    taste_vector: list[float] | None = None,
    user_id: int | None = None,
    k: int | None = None,
) -> Answer:
    """Answer `question` using only the passages the retriever finds.

    Ingredients named in the question filter the recipes ("no eggs" leaves out
    egg recipes). `user_context` (e.g. the user's daily goals) is passed to Gemini.
    For a logged-in user (see app/memory.py): `always_exclude` are ingredients they
    told us before they avoid or dislike; `taste_vector` nudges open-ended questions
    ("what's for dinner?") toward recipes like the ones they saved; `user_id` lets
    their own private recipes be found (everyone else's never are).
    `k`: how many passages per source (recipes, USDA); None = the retriever's default.
    """
    found = _find_ingredients(question, extractor)
    exclude = list(found.exclude)
    for name in _expand(always_exclude, extractor):
        if name not in exclude:
            exclude.append(name)
    include = [name for name in found.include if name not in exclude]
    # Taste only steers open-ended questions; a question naming ingredients says what it wants.
    bias = taste_vector if taste_vector is not None and not include else None

    # Search without the excluded words, so "no eggs" doesn't find egg-like recipes.
    extra = {"bias_vector": bias} if bias is not None else {}
    if user_id is not None:
        extra["user_id"] = user_id
    chunks = (retriever or get_retriever()).retrieve(
        found.search_text or question, k, include=include or None, exclude=exclude or None, **extra)
    context = "\n\n".join(part for part in (user_context, _filter_note(exclude)) if part) or None
    text = (generator or get_generator()).generate(
        question, [c.text for c in chunks], context=context)
    return Answer(text=text, sources=chunks, include=include, exclude=exclude,
                  remember_avoid=found.remember_avoid, remember_dislike=found.remember_dislike)


def _expand(names: list[str] | None, extractor: IngredientExtractor | None) -> list[str]:
    """Remembered "eggs" -> eggs, egg, egg whites... If that fails, use the names as they are."""
    if not names:
        return []
    from .ingredients import IngredientError, get_extractor

    try:
        return (extractor or get_extractor()).expand_exclusions(names)
    except (IngredientError, EmbeddingError) as exc:
        log.warning("Couldn't expand remembered exclusions, using them as is: %s", exc)
        return list(names)


def _filter_note(exclude: list[str]) -> str | None:
    """Tells Gemini the recipes were already filtered, so it doesn't doubt it, but stays honest."""
    if not exclude:
        return None
    shown = ", ".join(exclude[:10]) + (", ..." if len(exclude) > 10 else "")
    return ("The recipes were already filtered to leave out any whose ingredient list "
            f"includes: {shown}. Hidden ingredients (for example inside store-bought "
            "products) were not checked, so for allergies they should still check labels.")


def _find_ingredients(question: str, extractor: IngredientExtractor | None) -> Extraction:
    """Ingredients in the question. If that fails, answer without filters instead of failing."""
    # Imported here: ingredients.py also runs as a command (python -m app.rag.ingredients).
    from .ingredients import Extraction, IngredientError, get_extractor

    try:
        return (extractor or get_extractor()).extract(question)
    except (IngredientError, EmbeddingError) as exc:
        log.warning("Ingredient extraction failed, answering without filters: %s", exc)
        return Extraction()
