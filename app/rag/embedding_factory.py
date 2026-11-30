"""Create the configured embedding service.

Gemini is the only supported hosted embedding provider. OpenRouter and local
embeddings are intentionally rejected: there is no provider fallback and no
local-model path. The configured model is used verbatim.
"""
from __future__ import annotations

from app.config import EmbeddingSettings
from app.rag.embeddings import EmbeddingError, EmbeddingService
from app.rag.gemini import (
    DEFAULT_BASE_URL,
    DEFAULT_MODEL,
    GeminiEmbeddingService,
)


def create_embedding_service(settings: EmbeddingSettings | None = None) -> EmbeddingService:
    settings = settings or EmbeddingSettings.from_env()
    if settings.provider == "gemini":
        return GeminiEmbeddingService(
            api_key=settings.api_key,
            model=settings.model or DEFAULT_MODEL,
            base_url=settings.base_url or DEFAULT_BASE_URL,
        )
    raise EmbeddingError(
        f"Unsupported EMBEDDING_PROVIDER '{settings.provider}'. "
        "Supported: gemini. OpenRouter/local embeddings are not used; no fallback."
    )