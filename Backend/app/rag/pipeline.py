"""The whole pipeline: question -> retrieve -> generate -> answer with sources.

Deliberately thin. Each stage owns its own errors (`RetrievalError`,
`EmbeddingError`, `GenerationError`) and they pass through unchanged, so a
route can tell "the database is down" from "Gemini is rate-limiting us".
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .generator import BaseGenerator, get_generator
from .retriever import BaseRetriever, RetrievedChunk, get_retriever


@dataclass
class Answer:
    """The generated text and the passages it was given.

    `sources[i]` is passage `[i + 1]` in the prompt, so a citation like `[2]`
    in `text` resolves to `sources[1]` -- which carries the recipe or USDA link.
    """

    text: str
    sources: list[RetrievedChunk] = field(default_factory=list)


def answer(
    question: str,
    *,
    retriever: BaseRetriever | None = None,
    generator: BaseGenerator | None = None,
) -> Answer:
    """Answer `question` from retrieved passages only."""
    chunks = (retriever or get_retriever()).retrieve(question)
    text = (generator or get_generator()).generate(question, [c.text for c in chunks])
    return Answer(text=text, sources=chunks)
