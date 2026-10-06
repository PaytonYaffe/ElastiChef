"""Embedder: turns text into a vector (a list of 384 numbers).

Uses the `sentence-transformers/all-MiniLM-L6-v2` model (~90MB, runs locally).
Texts with similar meaning get similar vectors.

  * The database column must be `vector(384)` to match.
  * Questions and recipes must use the same model.
"""

from __future__ import annotations

import os
import threading
from typing import Sequence

from ._env import _env_int  # also loads .env

DEFAULT_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
DEFAULT_DIM = 384
DEFAULT_BATCH_SIZE = 64
DEFAULT_DEVICE = "cpu"


class EmbeddingError(RuntimeError):
    """Raised when embedding fails."""


class ModelUnavailable(EmbeddingError):
    """The model couldn't load (not installed, or the download failed)."""


class DimensionMismatch(EmbeddingError):
    """The model's vector size doesn't match the database's."""


class BaseEmbedder:
    """What every embedder must do.

    Return one vector per text, in the same order, each of size `dim`,
    and normalized (length 1). Checked in tests/test_embedder.py.
    """

    @property
    def dim(self) -> int:
        """Vector size. Must match the database column."""
        raise NotImplementedError

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed many texts at once."""
        raise NotImplementedError

    def embed_query(self, text: str) -> list[float]:
        """Embed one question. Same as a document for this model."""
        return self.embed_documents([text])[0]

    def status(self) -> str:
        """Short health message."""
        return "ok"


class SentenceTransformerEmbedder(BaseEmbedder):
    """The local MiniLM model.

    The model loads the first time it's used, not at startup,
    so the app and tests start fast.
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
        """The configured size. Checked against the real model when it loads."""
        return self._dim

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        texts = list(texts)
        if not texts:
            return []  # nothing to do, so don't load the model

        model = self._load()
        try:
            vectors = model.encode(
                texts,
                batch_size=self.batch_size,
                normalize_embeddings=True,
                convert_to_numpy=True,
                show_progress_bar=False,  # keeps terminal output clean
            )
        except Exception as exc:  # noqa: BLE001
            raise EmbeddingError(f"Embedding {len(texts)} texts failed: {exc}") from exc

        # Plain Python floats, so the database and JSON can handle them.
        return vectors.tolist()

    def status(self) -> str:
        state = "ok" if self._model is not None else "ok (model not loaded yet)"
        return f"{state}: {self.model_name}, dim={self._dim}, device={self.device}"

    def _load(self):
        """Load the model on first use, then reuse it."""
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
            except Exception as exc:  # noqa: BLE001
                raise ModelUnavailable(
                    f"Could not load embedding model {self.model_name!r} on device "
                    f"{self.device!r}: {exc}. The first run downloads weights from "
                    f"HuggingFace, so this needs network access once."
                ) from exc

            actual = model.get_sentence_embedding_dimension()
            if actual != self._dim:
                # Fail early with a clear message, instead of a confusing
                # database error later.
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
    """Return the shared embedder, creating it once."""
    global _default

    if _default is None:
        with _default_lock:
            if _default is None:
                _default = SentenceTransformerEmbedder()
    return _default


def reset_embedder() -> None:
    """Forget the shared embedder. Used by tests."""
    global _default

    _default = None
