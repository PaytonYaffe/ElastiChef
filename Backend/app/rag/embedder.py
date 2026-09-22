"""Text -> vector. The first stage of the RAG pipeline.

Current design: this module imports no web framework and opens no database connection. 

The model is `sentence-transformers/all-MiniLM-L6-v2`: 384 dimensions, ~90MB

  * The vector column in Postgres must be declared `vector(384)`. 
  * Queries and documents must be embedded by the *same* model.

Vectors come back L2-normalized, which makes cosine distance and inner product
agree."""

from __future__ import annotations

import os
import threading
from typing import Sequence

try:  # optional: lets `.env` work without making dotenv a hard dependency
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover - exercised only in a bare install
    pass


DEFAULT_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
DEFAULT_DIM = 384
DEFAULT_BATCH_SIZE = 64
DEFAULT_DEVICE = "cpu"


class EmbeddingError(RuntimeError):
    """Any failure producing embeddings.

    Callers catch this rather than a `sentence_transformers` exception type, so
    swapping the provider never ripples outward.
    """


class ModelUnavailable(EmbeddingError):
    """The model could not be loaded -- not installed, or the download failed."""


class DimensionMismatch(EmbeddingError):
    """The loaded model's width is not the width the database expects."""


class BaseEmbedder:
    """The whole interface. Keep it this small.

    Subclasses must, for both embedding methods:

      * return one vector per input text, in input order, each of width `dim`;
      * return them L2-normalized, so cosine distance and inner product agree;
      * raise `EmbeddingError` or a subclass for any failure to embed, so no
        caller ever sees a vendor exception type.

    None of that is checkable at runtime, so it is stated here as prose and
    left to `tests/test_embedder.py`. The stubs below raise rather than
    returning a placeholder, so a subclass that forgets one fails loudly at the
    call instead of handing back `None`.
    """

    @property
    def dim(self) -> int:
        """Output width. Must equal the `vector(N)` column width."""
        raise NotImplementedError

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed corpus passages. Batched -- one model call per batch."""
        raise NotImplementedError

    def embed_query(self, text: str) -> list[float]:
        """Embed a search query as a document. Correct only for symmetric models.

        An asymmetric model must override this: bge-style models want an
        instruction prefix on the query side only, and putting that here leaves
        every caller untouched.
        """
        return self.embed_documents([text])[0]

    def status(self) -> str:
        """One-line health string, for a /health endpoint to surface."""
        return "ok"


class SentenceTransformerEmbedder(BaseEmbedder):
    """A local sentence-transformers model.

    Curretly loaded lazily. Loading takes a few seconds and allocates ~90MB, 
    which is worth paying once on first use but not on every import 
    an import-time load would slow every CLI invocation and every test collection, 
    including the ones that never embed anything.
    """

    def __init__(
        self,
        model_name: str | None = None,
        *,
        dim: int | None = None,
        batch_size: int | None = None,
        device: str | None = None,
    ) -> None:
        self.model_name = model_name or os.getenv("EMBEDDING_MODEL") or DEFAULT_MODEL
        self.batch_size = batch_size or _env_int("EMBEDDING_BATCH_SIZE", DEFAULT_BATCH_SIZE)
        self.device = device or os.getenv("EMBEDDING_DEVICE") or DEFAULT_DEVICE
        self._dim = dim or _env_int("EMBEDDING_DIM", DEFAULT_DIM)

        self._model = None
        self._lock = threading.Lock()

    @property
    def dim(self) -> int:
        """The *configured* width, available without loading the model.

        Simply a check. The value is verified
        against the real model in `_load`. By the time vector exists the
        two are known to agree.
        """
        return self._dim

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        texts = list(texts)
        if not texts:
            # Short circuit: `model.encode([])` is a needless load on an empty
            # ingestion batch, which is a normal thing to hit at end of file.
            return []

        model = self._load()
        try:
            vectors = model.encode(
                texts,
                batch_size=self.batch_size,
                normalize_embeddings=True,
                convert_to_numpy=True,
                show_progress_bar=False,  # tqdm corrupts CLI progress and test output
            )
        except Exception as exc:  # noqa: BLE001 - vendor errors become ours
            raise EmbeddingError(f"Embedding {len(texts)} texts failed: {exc}") from exc

        # `.tolist()` yields plain floats. numpy's float32 survives neither
        # `json.dumps` nor a psycopg parameter bind.
        return vectors.tolist()

    def status(self) -> str:
        state = "ok" if self._model is not None else "ok (model not loaded yet)"
        return f"{state}: {self.model_name}, dim={self._dim}, device={self.device}"

    def _load(self):
        """Return the loaded model, loading it on first call.
        """
        if self._model is not None:
            return self._model

        with self._lock:
            if self._model is not None:
                return self._model

            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:
                raise ModelUnavailable(
                    "sentence-transformers is not installed. "
                    "Run: pip install -r requirements.txt"
                ) from exc

            try:
                model = SentenceTransformer(self.model_name, device=self.device)
            except Exception as exc:  # noqa: BLE001 - network, disk, bad name
                raise ModelUnavailable(
                    f"Could not load embedding model {self.model_name!r} on device "
                    f"{self.device!r}: {exc}. The first run downloads weights from "
                    f"HuggingFace, so this needs network access once."
                ) from exc

            actual = model.get_sentence_embedding_dimension()
            if actual != self._dim:
                # Caught here on purpose. Left alone, a wrong-width vector fails
                # much later inside a database insert, with an error that names
                # the column rather than the actual cause.
                raise DimensionMismatch(
                    f"Model {self.model_name!r} produces {actual}-dim vectors but "
                    f"EMBEDDING_DIM is {self._dim}. Set EMBEDDING_DIM={actual} and "
                    f"declare the vector column as vector({actual}), or choose a "
                    f"model whose width matches."
                )

            self._model = model
            return model


_default: BaseEmbedder | None = None
_default_lock = threading.Lock()


def get_embedder() -> BaseEmbedder:
    """Return the process-wide embedder.
    """
    global _default

    if _default is None:
        with _default_lock:
            if _default is None:
                _default = SentenceTransformerEmbedder()
    return _default


def reset_embedder() -> None:
    """Drop the cached embedder. For tests that change the environment."""
    global _default

    _default = None


def _env_int(name: str, default: int) -> int:
    """Read an int from the environment, ignoring blanks and junk.

    A malformed value falls back to the default rather than raising at import
    time, which would take down the whole app over one bad `.env` line.
    """
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default
