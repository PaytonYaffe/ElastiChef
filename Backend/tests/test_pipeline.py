"""Pipeline tests. Use a fake retriever and fake generator (no internet needed)."""

from __future__ import annotations

import pytest

from app.rag.generator import BaseGenerator, GenerationError
from app.rag.pipeline import Answer, answer
from app.rag.retriever import BaseRetriever, RetrievalError, RetrievedChunk

CHUNKS = [
    RetrievedChunk("recipe", 1, "Roast Chicken", "Recipe: Roast Chicken", 0.1, "example.com/1"),
    RetrievedChunk("usda", 171477, "Chicken breast", "USDA FoodData Central: ...", 812.0),
]


class FakeRetriever(BaseRetriever):
    def __init__(self, chunks=CHUNKS, error=None):
        self.chunks, self.error = chunks, error

    def retrieve(self, query, k=None):
        if self.error:
            raise self.error
        return list(self.chunks)


class RecordingGenerator(BaseGenerator):
    def __init__(self):
        self.calls = []

    @property
    def model_name(self):
        return "fake"

    def generate(self, question, chunks):
        self.calls.append((question, list(chunks)))
        return "Roast it [1]; 165 kcal per 100 g [2]."


def test_passes_passage_texts_in_order_and_returns_them_as_sources():
    generator = RecordingGenerator()

    result = answer("chicken?", retriever=FakeRetriever(), generator=generator)

    assert generator.calls == [("chicken?", ["Recipe: Roast Chicken", "USDA FoodData Central: ..."])]
    assert result == Answer(text="Roast it [1]; 165 kcal per 100 g [2].", sources=CHUNKS)


def test_nothing_retrieved_still_asks_the_generator():
    """Even with no passages, Gemini is still asked (it will say it doesn't know)."""
    generator = RecordingGenerator()

    result = answer("q", retriever=FakeRetriever(chunks=[]), generator=generator)

    assert generator.calls == [("q", [])]
    assert result.sources == []


def test_stage_errors_pass_through_unchanged():
    with pytest.raises(RetrievalError):
        answer("q", retriever=FakeRetriever(error=RetrievalError("db down")),
               generator=RecordingGenerator())

    class Failing(RecordingGenerator):
        def generate(self, question, chunks):
            raise GenerationError("rate limited")

    with pytest.raises(GenerationError):
        answer("q", retriever=FakeRetriever(), generator=Failing())
