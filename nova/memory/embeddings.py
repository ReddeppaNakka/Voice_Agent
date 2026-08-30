"""Text embedders for memory and document retrieval.

Everything here works fully offline. :class:`HashEmbedder` needs no model at all;
:class:`OllamaEmbedder` and :class:`SentenceTransformerEmbedder` are optional upgrades that
are only used when explicitly configured and available.
"""
from __future__ import annotations

import hashlib
import math
import re
from abc import ABC, abstractmethod
from array import array
from typing import TYPE_CHECKING, Any

from nova.logging.logger import get_logger

if TYPE_CHECKING:  # pragma: no cover
    from nova.app.config import MemoryConfig
    from nova.llm.base import LLMProvider
    from nova.llm.model_router import ModelRouter

log = get_logger(__name__)

_TOKEN_RE = re.compile(r"[a-z0-9ऀ-෿]+")


class EmbeddingError(RuntimeError):
    """Raised when an embedding backend fails to produce vectors."""


def hash_embedding(text: str, dims: int = 256) -> list[float]:
    """Cheap, deterministic bag-of-words + bigram hashing embedding (no model needed).

    Each unigram and adjacent bigram is hashed to a bucket with a sign; the resulting
    vector is L2-normalised. Good enough for keyword-ish retrieval offline; swap in
    Ollama embeddings for real semantic similarity.
    """
    vec = [0.0] * dims
    tokens = _TOKEN_RE.findall(text.lower())
    if not tokens:
        return vec
    grams = tokens + [a + "_" + b for a, b in zip(tokens, tokens[1:])]
    for tok in grams:
        h = hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(h[:4], "little") % dims
        sign = 1.0 if h[4] % 2 == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


class Embedder(ABC):
    """Turns text into fixed-size float vectors."""

    name: str = "base"

    @property
    @abstractmethod
    def dimensions(self) -> int:
        """Length of every vector returned by :meth:`embed`."""

    @abstractmethod
    def embed(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch of texts; the result has one vector per input, in order."""

    def embed_one(self, text: str) -> list[float]:
        """Convenience wrapper for a single text."""
        return self.embed([text])[0]


class HashEmbedder(Embedder):
    """Deterministic, model-free embedder built on :func:`hash_embedding`."""

    name = "hash"

    def __init__(self, dims: int = 256) -> None:
        self._dims = max(8, int(dims))

    @property
    def dimensions(self) -> int:
        return self._dims

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [hash_embedding(t, self._dims) for t in texts]


class OllamaEmbedder(Embedder):
    """Embeds with any :class:`LLMProvider` that implements ``embed`` (Ollama by default)."""

    name = "ollama"

    def __init__(self, provider: "LLMProvider", model: str, dims: int | None = None) -> None:
        self.provider = provider
        self.model = model
        self._dims = dims

    @property
    def dimensions(self) -> int:
        if self._dims is None:
            self._dims = len(self.embed(["dimension probe"])[0])
        return self._dims

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        try:
            vectors = self.provider.embed(texts, model=self.model)
        except Exception as e:  # noqa: BLE001
            raise EmbeddingError(f"{self.provider.name} embedding failed: {e}") from e
        if len(vectors) != len(texts):
            raise EmbeddingError(f"expected {len(texts)} vectors, got {len(vectors)}")
        out = [normalise([float(x) for x in v]) for v in vectors]
        if self._dims is None and out:
            self._dims = len(out[0])
        return out


class SentenceTransformerEmbedder(Embedder):
    """Local ``sentence-transformers`` model (optional dependency, imported lazily)."""

    name = "sentence-transformers"

    def __init__(self, model_name: str = "all-MiniLM-L6-v2") -> None:
        try:
            from sentence_transformers import SentenceTransformer  # type: ignore[import-not-found]
        except ImportError as e:  # pragma: no cover - depends on environment
            raise EmbeddingError(
                "sentence-transformers is not installed (pip install sentence-transformers)"
            ) from e
        self.model_name = model_name
        self._model: Any = SentenceTransformer(model_name)
        self._dims = int(self._model.get_sentence_embedding_dimension())

    @property
    def dimensions(self) -> int:
        return self._dims

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        try:
            arr = self._model.encode(texts, normalize_embeddings=True)
        except Exception as e:  # noqa: BLE001
            raise EmbeddingError(f"sentence-transformers failed: {e}") from e
        return [[float(x) for x in row] for row in arr]


def create_embedder(memory_config: "MemoryConfig", model_router: "ModelRouter | None" = None) -> Embedder:
    """Build the configured embedder, falling back to :class:`HashEmbedder` when unavailable."""
    wanted = memory_config.embedding_provider
    fallback = HashEmbedder(memory_config.embedding_dimensions)
    if wanted == "hash":
        return fallback
    if wanted == "ollama":
        if model_router is None or not _provider_available(model_router):
            log.warning("ollama embeddings requested but the provider is unavailable; using hash embedder")
            return fallback
        embedder = OllamaEmbedder(model_router.provider, model_router.embedding_model())
        try:
            embedder.dimensions  # probe once so failures surface at startup, not mid-query
        except EmbeddingError as e:
            log.warning("ollama embedding probe failed (%s); using hash embedder", e)
            return fallback
        return embedder
    if wanted == "sentence-transformers":
        try:
            return SentenceTransformerEmbedder()
        except EmbeddingError as e:
            log.warning("%s; using hash embedder", e)
            return fallback
    log.warning("unknown embedding provider %r; using hash embedder", wanted)
    return fallback


def _provider_available(router: "ModelRouter") -> bool:
    try:
        return bool(router.provider.is_available())
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------------ vector helpers
def to_blob(vec: list[float]) -> bytes:
    """Serialise a vector as little-endian float32 bytes for storage in SQLite."""
    return array("f", [float(x) for x in vec]).tobytes()


def from_blob(blob: bytes | None) -> list[float]:
    """Inverse of :func:`to_blob`; returns ``[]`` for ``None``/empty input."""
    if not blob:
        return []
    arr = array("f")
    arr.frombytes(bytes(blob)[: len(blob) - len(blob) % 4])
    return arr.tolist()


def normalise(vec: list[float]) -> list[float]:
    """Return the L2-normalised copy of ``vec`` (zero vectors are returned unchanged)."""
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0.0:
        return list(vec)
    return [v / norm for v in vec]


def cosine(a: list[float], b: list[float]) -> float:
    """Cosine similarity in ``[-1, 1]``; 0.0 when either vector is empty/zero or sizes differ."""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return max(-1.0, min(1.0, dot / (na * nb)))


__all__ = [
    "Embedder", "EmbeddingError", "HashEmbedder", "OllamaEmbedder", "SentenceTransformerEmbedder",
    "create_embedder", "hash_embedding", "to_blob", "from_blob", "cosine", "normalise",
]
