"""Pipeline tests. Use a fake extractor, retriever and generator (no internet needed)."""

from __future__ import annotations

import pytest

from app.rag.generator import BaseGenerator, GenerationError
from app.rag.ingredients import Extraction, IngredientError
from app.rag.pipeline import Answer, answer
from app.rag.retriever import BaseRetriever, RetrievalError, RetrievedChunk

CHUNKS = [
    RetrievedChunk("recipe", 1, "Roast Chicken", "Recipe: Roast Chicken", 0.1, "example.com/1"),
    RetrievedChunk("usda", 171477, "Chicken breast", "USDA FoodData Central: ...", 812.0),
]


class FakeExtractor:
    """Returns a fixed result, or raises `error`."""

    def __init__(self, include=(), exclude=(), error=None, search_text=""):
        self.result = Extraction(include=list(include), exclude=list(exclude), search_text=search_text)
        self.error = error

    def extract(self, message):
        if self.error:
            raise self.error
        return self.result

    def expand_exclusions(self, names):
        return [n for name in names for n in (name, name + " powder")]


class FakeRetriever(BaseRetriever):
    def __init__(self, chunks=CHUNKS, error=None):
        self.chunks, self.error = chunks, error
        self.filters = []

    def retrieve(self, query, k=None, *, include=None, exclude=None, bias_vector=None, user_id=None):
        self.queries = getattr(self, "queries", []) + [query]
        self.filters.append((include, exclude))
        self.k = k
        self.bias, self.user_id = bias_vector, user_id
        if self.error:
            raise self.error
        return list(self.chunks)


class RecordingGenerator(BaseGenerator):
    def __init__(self):
        self.calls = []

    @property
    def model_name(self):
        return "fake"

    def generate(self, question, chunks, context=None):
        self.calls.append((question, list(chunks), context))
        return "Roast it [1]; 165 kcal per 100 g [2]."


def test_passes_passage_texts_in_order_and_returns_them_as_sources():
    generator = RecordingGenerator()

    result = answer("chicken?", retriever=FakeRetriever(), generator=generator,
                    extractor=FakeExtractor())

    assert generator.calls == [("chicken?", ["Recipe: Roast Chicken", "USDA FoodData Central: ..."], None)]
    assert result == Answer(text="Roast it [1]; 165 kcal per 100 g [2].", sources=CHUNKS)


def test_nothing_retrieved_still_asks_the_generator():
    """Even with no passages, Gemini is still asked (it will say it doesn't know)."""
    generator = RecordingGenerator()

    result = answer("q", retriever=FakeRetriever(chunks=[]), generator=generator,
                    extractor=FakeExtractor())

    assert generator.calls == [("q", [], None)]
    assert result.sources == []


def test_found_ingredients_filter_the_search_and_come_back_in_the_answer():
    retriever = FakeRetriever()

    result = answer("chicken but no garlic", retriever=retriever, generator=RecordingGenerator(),
                    extractor=FakeExtractor(include=["chicken"], exclude=["garlic", "garlic powder"]))

    assert retriever.filters == [(["chicken"], ["garlic", "garlic powder"])]
    assert result.include == ["chicken"]
    assert result.exclude == ["garlic", "garlic powder"]


def test_search_leaves_out_excluded_words_but_gemini_sees_the_whole_question():
    retriever, generator = FakeRetriever(), RecordingGenerator()

    answer("allergic to eggs, dessert ideas", retriever=retriever, generator=generator,
           extractor=FakeExtractor(exclude=["eggs"], search_text="to dessert ideas"))

    assert retriever.queries == ["to dessert ideas"]
    assert generator.calls[0][0] == "allergic to eggs, dessert ideas"


def test_no_ingredients_means_no_filters():
    retriever = FakeRetriever()

    answer("what's for dinner?", retriever=retriever, generator=RecordingGenerator(),
           extractor=FakeExtractor())

    assert retriever.filters == [(None, None)]


def test_user_context_reaches_the_generator():
    generator = RecordingGenerator()

    answer("dinner ideas", retriever=FakeRetriever(), generator=generator,
           extractor=FakeExtractor(), user_context="protein: 50 left")

    assert generator.calls[0][2] == "protein: 50 left"


def test_gemini_is_told_what_was_filtered_out_and_the_goals():
    generator = RecordingGenerator()

    answer("no eggs", retriever=FakeRetriever(), generator=generator,
           extractor=FakeExtractor(exclude=["eggs", "egg"]), user_context="protein: 50 left")

    context = generator.calls[0][2]
    assert context.startswith("protein: 50 left")
    assert "leave out any whose ingredient list includes: eggs, egg." in context
    assert "check labels" in context


# --- memory -------------------------------------------------------------------


def test_remembered_exclusions_are_expanded_and_added():
    retriever = FakeRetriever()

    result = answer("dinner", retriever=retriever, generator=RecordingGenerator(),
                    extractor=FakeExtractor(exclude=["garlic"]), always_exclude=["nuts"])

    assert retriever.filters == [(None, ["garlic", "nuts", "nuts powder"])]
    assert result.exclude == ["garlic", "nuts", "nuts powder"]


def test_a_remembered_exclusion_beats_an_include():
    """Allergic to nuts, then asks for "nuts and rice": nuts stay out."""
    retriever = FakeRetriever()

    answer("nuts and rice", retriever=retriever, generator=RecordingGenerator(),
           extractor=FakeExtractor(include=["nuts", "rice"]), always_exclude=["nuts"])

    assert retriever.filters == [(["rice"], ["nuts", "nuts powder"])]


def test_taste_steers_only_open_questions():
    open_q, specific = FakeRetriever(), FakeRetriever()

    answer("what's for dinner?", retriever=open_q, generator=RecordingGenerator(),
           extractor=FakeExtractor(), taste_vector=[1.0, 0.0])
    answer("chicken and rice", retriever=specific, generator=RecordingGenerator(),
           extractor=FakeExtractor(include=["chicken", "rice"]), taste_vector=[1.0, 0.0])

    assert open_q.bias == [1.0, 0.0]
    assert specific.bias is None


def test_k_reaches_the_search():
    retriever = FakeRetriever()

    answer("q", retriever=retriever, generator=RecordingGenerator(), extractor=FakeExtractor(), k=3)

    assert retriever.k == 3


def test_user_id_reaches_the_search():
    retriever = FakeRetriever()

    answer("q", retriever=retriever, generator=RecordingGenerator(), extractor=FakeExtractor(), user_id=7)

    assert retriever.user_id == 7


def test_lasting_preferences_come_back_in_the_answer():
    found = FakeExtractor(exclude=["eggs"])
    found.result.remember_avoid = ["eggs"]

    result = answer("I'm allergic to eggs", retriever=FakeRetriever(), generator=RecordingGenerator(),
                    extractor=found)

    assert result.remember_avoid == ["eggs"] and result.remember_dislike == []


def test_extraction_failure_answers_without_filters():
    """A broken ingredient list shouldn't stop the chatbot from answering."""
    retriever = FakeRetriever()

    result = answer("chicken", retriever=retriever, generator=RecordingGenerator(),
                    extractor=FakeExtractor(error=IngredientError("no vocabulary")))

    assert retriever.filters == [(None, None)]
    assert result.include == [] and result.exclude == []


def test_stage_errors_pass_through_unchanged():
    with pytest.raises(RetrievalError):
        answer("q", retriever=FakeRetriever(error=RetrievalError("db down")),
               generator=RecordingGenerator(), extractor=FakeExtractor())

    class Failing(RecordingGenerator):
        def generate(self, question, chunks, context=None):
            raise GenerationError("rate limited")

    with pytest.raises(GenerationError):
        answer("q", retriever=FakeRetriever(), generator=Failing(), extractor=FakeExtractor())
