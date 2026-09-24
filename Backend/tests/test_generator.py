"""Generator tests, in two tiers.

The offline tier runs everywhere and covers the parts that are ours: the
interface contract, prompt assembly, and the error paths. It never touches the
network, so it stays green in CI and on a plane.

The live tier is marked `live` and skipped without an API key. It spends
free-tier quota -- a few requests per run against a daily cap -- so it is opt-in
via `pytest -m live` rather than part of the default run.
"""

from __future__ import annotations

import os

import pytest

from app.rag.generator import (
    DEFAULT_MODEL,
    BaseGenerator,
    GeminiGenerator,
    GenerationError,
    GeneratorUnavailable,
    build_prompt,
    get_generator,
    reset_generator,
)

CHICKEN = "Chicken breast, roasted, skinless: 165 calories and 31 g protein per 100 g."
SALMON = "Atlantic salmon, cooked: 206 calories, 22 g protein and 12 g fat per 100 g."
CHUNKS = [CHICKEN, SALMON]

HAS_KEY = bool(os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"))
requires_key = pytest.mark.skipif(HAS_KEY is False, reason="no Gemini API key set")


class FakeGenerator(BaseGenerator):
    """A generator that conforms without calling anything.

    Proves the interface is implementable off-vendor, which is the whole reason
    `BaseGenerator` exists.
    """

    @property
    def model_name(self) -> str:
        return "fake"

    def generate(self, question: str, chunks):
        return f"answered {question!r} from {len(chunks)} chunks"


# --- the interface -----------------------------------------------------------


def test_a_subclass_only_has_to_implement_two_things():
    fake = FakeGenerator()

    assert fake.model_name == "fake"
    assert fake.generate("q", CHUNKS) == "answered 'q' from 2 chunks"
    assert fake.status() == "ok"  # inherited default


def test_unimplemented_stubs_raise_rather_than_return_none():
    class Incomplete(BaseGenerator):
        pass

    with pytest.raises(NotImplementedError):
        Incomplete().generate("q", CHUNKS)
    with pytest.raises(NotImplementedError):
        Incomplete().model_name


# --- prompt assembly ---------------------------------------------------------


def test_prompt_contains_the_question_and_every_chunk():
    prompt = build_prompt("how much protein is in chicken?", CHUNKS)

    assert "how much protein is in chicken?" in prompt
    for chunk in CHUNKS:
        assert chunk in prompt


def test_chunks_are_numbered_from_one_so_citations_resolve():
    prompt = build_prompt("q", CHUNKS)

    assert "[1] " + CHICKEN in prompt
    assert "[2] " + SALMON in prompt
    assert "[0]" not in prompt


def test_no_chunks_is_not_an_error():
    """An empty retrieval is a normal result, not a crash."""
    prompt = build_prompt("q", [])

    assert "no context passages" in prompt
    assert "q" in prompt


# --- configuration -----------------------------------------------------------


def test_model_is_pinned_not_an_alias():
    """An alias would be hot-swapped under us on Google's schedule."""
    assert "latest" not in DEFAULT_MODEL
    assert DEFAULT_MODEL == "gemini-3.5-flash-lite"


def test_env_overrides_the_default_model(monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.8-flash")

    assert GeminiGenerator().model_name == "gemini-3.8-flash"


def test_explicit_arguments_beat_the_environment(monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "from-env")

    assert GeminiGenerator("explicit").model_name == "explicit"


def test_junk_in_the_environment_falls_back_to_the_default(monkeypatch):
    monkeypatch.setenv("GEMINI_TEMPERATURE", "not-a-number")
    monkeypatch.setenv("GEMINI_MAX_OUTPUT_TOKENS", "")

    generator = GeminiGenerator()

    assert generator.temperature == 0.2
    assert generator.max_output_tokens == 1024


def test_retries_never_drop_below_one(monkeypatch):
    """A 0 would skip the call loop and report a rate limit that never happened."""
    monkeypatch.setenv("GEMINI_MAX_RETRIES", "0")

    assert GeminiGenerator().max_retries == 1


# --- failure paths -----------------------------------------------------------


def test_missing_api_key_names_the_variable_to_set(monkeypatch):
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(GeneratorUnavailable) as exc_info:
        GeminiGenerator().generate("q", CHUNKS)

    assert "GEMINI_API_KEY" in str(exc_info.value)


def test_empty_question_fails_before_spending_quota(monkeypatch):
    """Caught locally: a blank question would burn a request to say nothing."""
    monkeypatch.setenv("GEMINI_API_KEY", "irrelevant-never-used")

    with pytest.raises(GenerationError) as exc_info:
        GeminiGenerator().generate("   ", CHUNKS)

    assert "empty question" in str(exc_info.value)


def test_status_never_leaks_the_key(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "super-secret-value")

    status = GeminiGenerator().status()

    assert "super-secret-value" not in status
    assert "GEMINI_API_KEY" in status


def test_status_says_so_when_there_is_no_key(monkeypatch):
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(name, raising=False)

    assert "no api key" in GeminiGenerator().status()


# --- the shared instance -----------------------------------------------------


def test_get_generator_returns_one_shared_instance():
    reset_generator()
    try:
        assert get_generator() is get_generator()
    finally:
        reset_generator()


def test_reset_generator_lets_the_environment_change(monkeypatch):
    reset_generator()
    try:
        monkeypatch.setenv("GEMINI_MODEL", "first-model")
        assert get_generator().model_name == "first-model"

        monkeypatch.setenv("GEMINI_MODEL", "second-model")
        assert get_generator().model_name == "first-model"  # still cached

        reset_generator()
        assert get_generator().model_name == "second-model"
    finally:
        reset_generator()


# --- live: real API calls ----------------------------------------------------


@pytest.mark.live
@requires_key
def test_answers_a_question_from_the_passages():
    answer = GeminiGenerator().generate(
        "how much protein is in chicken breast per 100 g?", CHUNKS
    )

    assert answer.strip()
    assert "31" in answer


@pytest.mark.live
@requires_key
def test_declines_when_the_passages_do_not_cover_the_question():
    """The failure that matters in RAG is confident invention, not silence."""
    answer = GeminiGenerator().generate(
        "what is the capital of France?", CHUNKS
    ).lower()

    assert "paris" not in answer
