"""Provider-independent text embeddings interface.

The application depends only on the ``EmbeddingService`` interface. The active
implementation is ``GeminiEmbeddingService`` (hosted, embeddings only), created
by ``app.rag.embedding_factory``. There is no local model and no fallback.
"""
from __future__ import annotations

from abc import ABC, abstractmethod


class EmbeddingError(Exception):
    """Embedding configuration, transport, or response failure (sanitized)."""


class EmbeddingService(ABC):
    """Minimal embedding interface used by ingestion and retrieval."""

    provider: str = "abstract"

    @property
    @abstractmethod
    def name(self) -> str:
        """Stable model identifier (stored with the vectors to detect changes)."""
        raise NotImplementedError

    @property
    @abstractmethod
    def dimension(self) -> int:
        """Length of each embedding vector, verified against a real response."""
        raise NotImplementedError

    @abstractmethod
    def embed(
        self,
        texts: list[str],
        *,
        purpose: str | None = None,
    ) -> list[list[float]]:
        """Embed a batch of texts, preserving input order. Must not leak keys.

        ``purpose`` is ``"document"`` or ``"query"`` for providers that support
        asymmetric retrieval task types; providers without that feature ignore it.
        """
        raise NotImplementedError

    def embed_one(self, text: str, *, purpose: str | None = None) -> list[float]:
        """Convenience wrapper for a single text."""
        return self.embed([text], purpose=purpose)[0]
