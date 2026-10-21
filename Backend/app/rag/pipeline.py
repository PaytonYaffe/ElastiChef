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


def answer(
    question: str,
    *,
    retriever: BaseRetriever | None = None,
    generator: BaseGenerator | None = None,
    extractor: IngredientExtractor | None = None,
    user_context: str | None = None,
) -> Answer:
    """Answer `question` using only the passages the retriever finds.

    Ingredients named in the question filter the recipes ("no eggs" leaves out
    egg recipes). `user_context` (e.g. the user's daily goals) is passed to Gemini.
    """
    found = _find_ingredients(question, extractor)
    # Search without the excluded words, so "no eggs" doesn't find egg-like recipes.
    chunks = (retriever or get_retriever()).retrieve(
        found.search_text or question, include=found.include or None, exclude=found.exclude or None)
    context = "\n\n".join(part for part in (user_context, _filter_note(found)) if part) or None
    text = (generator or get_generator()).generate(
        question, [c.text for c in chunks], context=context)
    return Answer(text=text, sources=chunks, include=found.include, exclude=found.exclude)


def _filter_note(found: Extraction) -> str | None:
    """Tells Gemini the recipes were already filtered, so it doesn't doubt it, but stays honest."""
    if not found.exclude:
        return None
    shown = ", ".join(found.exclude[:10]) + (", ..." if len(found.exclude) > 10 else "")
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
