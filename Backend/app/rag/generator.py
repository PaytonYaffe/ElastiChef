"""Question + retrieved chunks -> grounded answer. The last stage of the RAG pipeline.

Same shape as `embedder.py`: no web framework imported, no database connection
opened.

The model is `gemini-3.5-flash-lite`, called through the `google-genai` SDK.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Sequence

from ._env import _env_float, _env_int  # importing this also loads `.env`

DEFAULT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_TEMPERATURE = 0.2
DEFAULT_MAX_OUTPUT_TOKENS = 1024
DEFAULT_MAX_RETRIES = 3
DEFAULT_BACKOFF_SECONDS = 2.0

API_KEY_VARS = ("GEMINI_API_KEY", "GOOGLE_API_KEY")

SYSTEM_INSTRUCTION = """\
You are a careful assistant answering questions about food, nutrition, and recipes.

Answer using ONLY the numbered context passages provided. They are the entire
world for this question.

  * If the passages do not contain the answer, say so plainly and stop. Do not
    fall back on general knowledge, and do not guess at a number.
  * Cite the passages you used by number, like [1] or [2, 3].
  * Prefer the passages' own figures and wording over paraphrase when quoting
    quantities.
  * Be concise. Answer the question that was asked."""


class GenerationError(RuntimeError):
    """Any failure producing an answer.

    Callers catch this rather than a `google.genai` exception type, so swapping
    the provider never ripples outward.
    """


class GeneratorUnavailable(GenerationError):
    """The generator could not be used -- SDK not installed, or no API key."""


class RateLimited(GenerationError):
    """The API returned 429 and the retries were exhausted.

    Its own type because on the free tier this is normal, not a bug. A caller can catch it specifically to back off or degrade, instead of
    treating it like a malformed request.
    """


class BaseGenerator:
    """The whole interface. Keep it this small.
    """

    @property
    def model_name(self) -> str:
        """The pinned model ID this generator calls."""
        raise NotImplementedError

    def generate(self, question: str, chunks: Sequence[str]) -> str:
        """Answer `question` using only `chunks`."""
        raise NotImplementedError

    def status(self) -> str:
        """One-line health string, for a /health endpoint to surface."""
        return "ok"


def build_prompt(question: str, chunks: Sequence[str]) -> str:
    """Assemble the user turn: numbered context, then the question.

    Split out and named because this is the piece that decides whether the
    answer is trustworthy. The numbering is what makes the citations in
    `SYSTEM_INSTRUCTION` resolvable, so the two are edited together.

    An empty `chunks` is deliberately not an error: it is what a retriever
    returns when nothing matched, and the honest answer to that is the model
    saying it has no basis to answer rather than the pipeline raising.
    """
    if not chunks:
        context = "(no context passages were retrieved)"
    else:
        context = "\n\n".join(f"[{i}] {chunk}" for i, chunk in enumerate(chunks, start=1))

    return f"Context passages:\n\n{context}\n\nQuestion: {question}"


class GeminiGenerator(BaseGenerator):
    """Gemini via the `google-genai` SDK.
    """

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
        # At least one attempt: a 0 here would skip the loop entirely and
        # report a rate limit that was never hit.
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

    def generate(self, question: str, chunks: Sequence[str]) -> str:
        question = question.strip()
        if not question:
            raise GenerationError("Cannot generate an answer for an empty question.")

        client = self._load()
        from google.genai import errors, types  # safe here: `_load` proved it imports

        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_INSTRUCTION,
            temperature=self.temperature,
            max_output_tokens=self.max_output_tokens,
        )

        last_error: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                response = client.models.generate_content(
                    model=self._model_name,
                    contents=build_prompt(question, chunks),
                    config=config,
                )
            except errors.APIError as exc:
                if getattr(exc, "code", None) != 429:
                    raise GenerationError(
                        f"Gemini call to {self._model_name!r} failed "
                        f"({getattr(exc, 'code', 'no code')}): {exc}"
                    ) from exc
                # 429. Sleep and retry, unless that was the last attempt.
                last_error = exc
                if attempt < self.max_retries - 1:
                    time.sleep(DEFAULT_BACKOFF_SECONDS * (2**attempt))
                continue
            except Exception as exc:  # noqa: BLE001 - transport, timeout, bad arg
                raise GenerationError(
                    f"Gemini call to {self._model_name!r} failed: {exc}"
                ) from exc

            text = (response.text or "").strip()
            if not text:
                # A blocked or truncated response comes back with no text. Left
                # alone this returns "" and looks like the model had nothing to
                # say, which hides a safety block or a max_output_tokens cut.
                raise GenerationError(
                    f"Gemini returned no text for {self._model_name!r}. The response was "
                    f"likely blocked or truncated at max_output_tokens="
                    f"{self.max_output_tokens}."
                )
            return text

        raise RateLimited(
            f"Gemini rate-limited {self._model_name!r} after {self.max_retries} attempts. "
            f"Free-tier limits are per-project and reset at midnight Pacific; see "
            f"https://aistudio.google.com/rate-limit. Last error: {last_error}"
        ) from last_error

    def status(self) -> str:
        """Health string. Reports whether a key is present, never the key."""
        key_var = next((name for name in API_KEY_VARS if os.getenv(name)), None)
        if key_var is None:
            return f"no api key: set {API_KEY_VARS[0]}, model={self._model_name}"

        state = "ok" if self._client is not None else "ok (client not built yet)"
        return (
            f"{state}: {self._model_name}, key from {key_var}, "
            f"temperature={self.temperature}, max_output_tokens={self.max_output_tokens}"
        )

    def _load(self):
        """Return the client, building it on first call.

        Double-checked locking, same as the embedder: the fast path is a plain
        attribute read, and the lock only guards the one-time construction.
        """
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
                # Checked before constructing the client so the error names the
                # variable to set. The SDK's own failure arrives later, at the
                # first call, and is far less obvious.
                raise GeneratorUnavailable(
                    f"No Gemini API key. Set {API_KEY_VARS[0]} in your .env "
                    f"(or {API_KEY_VARS[1]}). Create one at "
                    f"https://aistudio.google.com/apikey"
                )

            try:
                # No api_key= argument: the SDK reads GEMINI_API_KEY/GOOGLE_API_KEY
                # itself, which keeps the key out of our call sites and tracebacks.
                self._client = genai.Client()
            except Exception as exc:  # noqa: BLE001 - bad key format, bad config
                raise GeneratorUnavailable(
                    f"Could not build the Gemini client: {exc}"
                ) from exc

            return self._client


_default: BaseGenerator | None = None
_default_lock = threading.Lock()


def get_generator() -> BaseGenerator:
    """Return the process-wide generator.

    A single shared instance so the client is built once per process rather
    than once per request. Everything outside this module should go through
    here instead of constructing a generator directly.
    """
    global _default

    if _default is None:
        with _default_lock:
            if _default is None:
                _default = GeminiGenerator()
    return _default


def reset_generator() -> None:
    """Drop the cached generator. For tests that change the environment."""
    global _default

    _default = None
