"""Generator tests.

Most tests run offline (no internet, no quota used).
Tests marked `live` call the real Gemini API and need GEMINI_API_KEY.
Skip them with: pytest -m "not live"
"""

from __future__ import annotations

import os

import pytest

from app.rag.generator import (
    DEFAULT_MODEL,
    BaseGenerator,
    GeminiGenerator,
    GenerationError,
    RateLimited,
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
    """A fake generator that doesn't call Gemini."""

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
    """No passages found is allowed, not an error."""
    prompt = build_prompt("q", [])

    assert "no context passages" in prompt
    assert "q" in prompt


class _FakeModels:
    """Stands in for Gemini's client.models: raises the given errors, then answers."""

    def __init__(self, codes, text="ok"):
        self.codes, self.text, self.calls = list(codes), text, 0

    def generate_content(self, **kwargs):
        from google.genai import errors

        self.calls += 1
        if self.codes:
            code = self.codes.pop(0)
            raise errors.APIError(code, {"error": {"code": code, "message": "busy"}})
        return type("Response", (), {"text": self.text})()


def _with_fake_client(monkeypatch, models):
    gen = GeminiGenerator(max_retries=3)
    monkeypatch.setattr(gen, "_load", lambda: type("Client", (), {"models": models})())
    monkeypatch.setattr("app.rag.generator.time.sleep", lambda seconds: None)
    return gen


def test_overloaded_503_is_retried(monkeypatch):
    models = _FakeModels([503, 503])
    gen = _with_fake_client(monkeypatch, models)

    assert gen.generate("q", CHUNKS) == "ok"
    assert models.calls == 3


def test_still_overloaded_is_a_generation_error_not_a_rate_limit(monkeypatch):
    gen = _with_fake_client(monkeypatch, _FakeModels([503, 503, 503]))

    with pytest.raises(GenerationError, match="overloaded") as info:
        gen.generate("q", CHUNKS)
    assert not isinstance(info.value, RateLimited)


def test_generate_json_parses_the_answer(monkeypatch):
    gen = _with_fake_client(monkeypatch, _FakeModels([], text='{"lines": [], "servings": 2}'))

    assert gen.generate_json("system", "prompt", {"type": "object"}) == {"lines": [], "servings": 2}


def test_generate_json_rejects_broken_json(monkeypatch):
    gen = _with_fake_client(monkeypatch, _FakeModels([], text="not json"))

    with pytest.raises(GenerationError, match="invalid JSON"):
        gen.generate_json("system", "prompt", {"type": "object"})


def test_user_context_goes_before_the_question():
    prompt = build_prompt("dinner ideas", CHUNKS, context="protein: target 120, 50 left")

    assert "About the user:\nprotein: target 120, 50 left" in prompt
    assert prompt.index("About the user") < prompt.index("Question: dinner ideas")


def test_no_user_context_means_no_about_section():
    assert "About the user" not in build_prompt("q", CHUNKS)
    assert "About the user" not in build_prompt("q", CHUNKS, context="   ")


# --- configuration -----------------------------------------------------------


def test_model_is_pinned_not_an_alias():
    """Use an exact model version, not "latest", so it can't change on us."""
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
    """Even with retries set to 0, Gemini is still called once."""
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
    """An empty question is rejected before calling Gemini (saves quota)."""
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
    """Gemini must say it doesn't know instead of making up an answer."""
    answer = GeminiGenerator().generate(
        "what is the capital of France?", CHUNKS
    ).lower()

    assert "paris" not in answer
