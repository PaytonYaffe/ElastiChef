"""Pipeline: question -> retrieve passages -> Gemini answer with sources."""

from __future__ import annotations

from dataclasses import dataclass, field

from .generator import BaseGenerator, get_generator
from .retriever import BaseRetriever, RetrievedChunk, get_retriever


@dataclass
class Answer:
    """The answer text plus the passages it used.

    Citation [1] in `text` is `sources[0]`, [2] is `sources[1]`, and so on.
    """

    text: str
    sources: list[RetrievedChunk] = field(default_factory=list)


def answer(
    question: str,
    *,
    retriever: BaseRetriever | None = None,
    generator: BaseGenerator | None = None,
) -> Answer:
    """Answer `question` using only the passages the retriever finds."""
    chunks = (retriever or get_retriever()).retrieve(question)
    text = (generator or get_generator()).generate(question, [c.text for c in chunks])
    return Answer(text=text, sources=chunks)
