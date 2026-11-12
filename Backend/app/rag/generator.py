"""Generator: Gemini writes an answer using only the passages we give it.

Model: `gemini-3.5-flash-lite`, called with the `google-genai` library.
Needs GEMINI_API_KEY in .env.
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Sequence

from ._env import _env_float, _env_int  # also loads .env

DEFAULT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_TEMPERATURE = 0.2
DEFAULT_MAX_OUTPUT_TOKENS = 1024
DEFAULT_MAX_RETRIES = 3
DEFAULT_BACKOFF_SECONDS = 2.0

API_KEY_VARS = ("GEMINI_API_KEY", "GOOGLE_API_KEY")
# Worth retrying: 429 = too many requests, 503 = Google's servers are busy.
RETRY_CODES = (429, 503)

# The rules Gemini follows. This is what stops it from making things up.
SYSTEM_INSTRUCTION = """\
You are a careful assistant answering questions about food, nutrition, and recipes.

Answer using ONLY the numbered context passages provided. They are the entire
world for this question.

  * If no passage is relevant, say so plainly and stop. Do not fall back on
    general knowledge, and do not guess at a number.
  * If passages are relevant but don't cover every part of the question,
    still present them and say briefly what you can't confirm.
  * Recipe passages contain no nutrition data, so never state a recipe's
    calories, protein, or other amounts yourself. The app shows an estimated
    calorie and protein count with each recipe separately. Don't say that
    nutrition information is missing; if nutrition matters to the question,
    say the estimates shown with each recipe may not be exact.
  * If an "About the user" section is given (such as their daily goals and
    what is left today), use it to choose and frame suggestions.
  * Refer to recipes and foods by their names. Never cite passage numbers
    such as [1] or [2, 3]; the app shows the recipes separately.
  * Prefer the passages' own figures and wording over paraphrase when quoting
    quantities.
  * Be concise. Answer the question that was asked."""


class GenerationError(RuntimeError):
    """Raised when Gemini fails to produce an answer."""


class GeneratorUnavailable(GenerationError):
    """Gemini can't be used: library not installed, or no API key."""


class RateLimited(GenerationError):
    """Gemini said "too many requests" (429), even after retrying.

    Normal on the free tier, so it gets its own error type.
    """


class BaseGenerator:
    """What every generator must do."""

    @property
    def model_name(self) -> str:
        """The model this generator uses."""
        raise NotImplementedError

    def generate(self, question: str, chunks: Sequence[str], context: str | None = None) -> str:
        """Answer `question` using only `chunks`. `context` is optional info about the user."""
        raise NotImplementedError

    def generate_json(self, system: str, prompt: str, schema: dict) -> dict:
        """Return JSON following `schema`. Optional: only needed for structured tasks."""
        raise NotImplementedError

    def status(self) -> str:
        """Short health message."""
        return "ok"


def build_prompt(question: str, chunks: Sequence[str], context: str | None = None) -> str:
    """Build the message for Gemini: numbered passages, about the user, then the question.

    The numbers [1], [2]... are what Gemini cites in its answer.
    No passages is fine: Gemini will then say it doesn't know.
    `context` (e.g. the user's daily goals) is added only when given.
    """
    if not chunks:
        passages = "(no context passages were retrieved)"
    else:
        passages = "\n\n".join(f"[{i}] {chunk}" for i, chunk in enumerate(chunks, start=1))

    about = f"About the user:\n{context.strip()}\n\n" if context and context.strip() else ""
    return f"Context passages:\n\n{passages}\n\n{about}Question: {question}"


class GeminiGenerator(BaseGenerator):
    """Answers questions with Gemini."""

    def __init__(
        self,
        model_name: str | None = None,
        *,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
        max_retries: int | None = None,
    ) -> None:
        self._model_name = model_name or os.getenv("GEMINI_MODEL") or DEFAULT_MODEL
        self.temperature = (
            temperature if temperature is not None
            else _env_float("GEMINI_TEMPERATURE", DEFAULT_TEMPERATURE)
        )
        self.max_output_tokens = max_output_tokens or _env_int(
            "GEMINI_MAX_OUTPUT_TOKENS", DEFAULT_MAX_OUTPUT_TOKENS
        )
        # Always try at least once.
        self.max_retries = max(
            1,
            max_retries if max_retries is not None
            else _env_int("GEMINI_MAX_RETRIES", DEFAULT_MAX_RETRIES),
        )

        self._client = None
        self._lock = threading.Lock()

    @property
    def model_name(self) -> str:
        return self._model_name

    def generate(self, question: str, chunks: Sequence[str], context: str | None = None) -> str:
        question = question.strip()
        if not question:
            raise GenerationError("Cannot generate an answer for an empty question.")

        from google.genai import types

        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_INSTRUCTION,
            temperature=self.temperature,
            max_output_tokens=self.max_output_tokens,
        )
        return self._call(build_prompt(question, chunks, context), config)

    def generate_json(self, system: str, prompt: str, schema: dict) -> dict:
        """Ask Gemini for JSON that follows `schema` (a JSON Schema). Returns it parsed.

        Used for structured tasks like reading ingredient lines, not for chat answers.
        """
        from google.genai import types

        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=0.0,  # same input -> same output, as far as possible
            max_output_tokens=max(self.max_output_tokens, 4096),
            response_mime_type="application/json",
            response_json_schema=schema,
        )
        text = self._call(prompt, config)
        try:
            return json.loads(text)
        except ValueError as exc:
            raise GenerationError(f"Gemini returned invalid JSON: {exc}") from exc

    def _call(self, contents: str, config) -> str:
        """One Gemini request, retried when Google is busy. Returns the text."""
        client = self._load()
        from google.genai import errors

        last_error: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                response = client.models.generate_content(
                    model=self._model_name,
                    contents=contents,
                    config=config,
                )
            except errors.APIError as exc:
                if getattr(exc, "code", None) not in RETRY_CODES:
                    raise GenerationError(
                        f"Gemini call to {self._model_name!r} failed "
                        f"({getattr(exc, 'code', 'no code')}): {exc}"
                    ) from exc
                # Too many requests or overloaded: wait (2s, 4s, 8s...) and try again.
                last_error = exc
                if attempt < self.max_retries - 1:
                    time.sleep(DEFAULT_BACKOFF_SECONDS * (2**attempt))
                continue
            except Exception as exc:  # noqa: BLE001
                raise GenerationError(
                    f"Gemini call to {self._model_name!r} failed: {exc}"
                ) from exc

            text = (response.text or "").strip()
            if not text:
                # Empty answer usually means it was blocked or cut off.
                raise GenerationError(
                    f"Gemini returned no text for {self._model_name!r}. The response was "
                    f"likely blocked or truncated at max_output_tokens="
                    f"{self.max_output_tokens}."
                )
            return text

        if getattr(last_error, "code", None) != 429:
            # Still overloaded (503) after every retry: not a quota problem.
            raise GenerationError(
                f"Gemini {self._model_name!r} was overloaded for {self.max_retries} attempts "
                f"(Google says this is usually temporary). Last error: {last_error}"
            ) from last_error
        raise RateLimited(
            f"Gemini rate-limited {self._model_name!r} after {self.max_retries} attempts. "
            f"Free-tier limits are per-project and reset at midnight Pacific; see "
            f"https://aistudio.google.com/rate-limit. Last error: {last_error}"
        ) from last_error

    def status(self) -> str:
        """Says whether a key is set (never shows the key itself)."""
        key_var = next((name for name in API_KEY_VARS if os.getenv(name)), None)
        if key_var is None:
            return f"no api key: set {API_KEY_VARS[0]}, model={self._model_name}"

        state = "ok" if self._client is not None else "ok (client not built yet)"
        return (
            f"{state}: {self._model_name}, key from {key_var}, "
            f"temperature={self.temperature}, max_output_tokens={self.max_output_tokens}"
        )

    def _load(self):
        """Create the Gemini client on first use, then reuse it."""
        if self._client is not None:
            return self._client

        with self._lock:
            if self._client is not None:
                return self._client

            try:
                from google import genai
            except ImportError as exc:
                raise GeneratorUnavailable(
                    "google-genai is not installed. "
                    "Run: pip install -r requirements.txt"
                ) from exc

            if not any(os.getenv(name) for name in API_KEY_VARS):
                # Clear message telling you which setting to add.
                raise GeneratorUnavailable(
                    f"No Gemini API key. Set {API_KEY_VARS[0]} in your .env "
                    f"(or {API_KEY_VARS[1]}). Create one at "
                    f"https://aistudio.google.com/apikey"
                )

            try:
                # The library reads the API key from .env by itself.
                self._client = genai.Client()
            except Exception as exc:  # noqa: BLE001
                raise GeneratorUnavailable(
                    f"Could not build the Gemini client: {exc}"
                ) from exc

            return self._client


_default: BaseGenerator | None = None
_default_lock = threading.Lock()


def get_generator() -> BaseGenerator:
    """Return the shared generator, creating it once."""
    global _default

    if _default is None:
        with _default_lock:
            if _default is None:
                _default = GeminiGenerator()
    return _default


def reset_generator() -> None:
    """Forget the shared generator. Used by tests."""
    global _default

    _default = None
