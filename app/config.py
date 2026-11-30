"""Application configuration loaded from environment variables (.env).

Secrets are never hard-coded. See .env.example for the required variables.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"

load_dotenv(PROJECT_ROOT / ".env")

# Active RAG collection. The original OpenRouter index (olist_knowledge) is kept
# unchanged as a rollback artifact; the evaluated Gemini index is the default.
# Override with RAG_COLLECTION in .env to roll back without touching either index.
ACTIVE_RAG_COLLECTION = os.getenv("RAG_COLLECTION", "olist_knowledge_gemini_v1")


@dataclass(frozen=True)
class DatabaseSettings:
    """PostgreSQL connection settings (Phase 1: admin/import user)."""

    host: str
    port: int
    dbname: str
    user: str
    password: str

    @classmethod
    def from_env(cls) -> DatabaseSettings:
        return cls(
            host=os.getenv("PGHOST", "localhost"),
            port=int(os.getenv("PGPORT", "5432")),
            dbname=os.getenv("PGDATABASE", "olist_copilot"),
            user=os.getenv("PGUSER", "postgres"),
            password=os.getenv("PGPASSWORD", ""),
        )


@dataclass(frozen=True)
class ReadOnlyDatabaseSettings:
    """Dedicated read-only role for executing generated queries (Phase 5, L3).

    Kept separate from the admin/import DatabaseSettings (refinement #9). Shares
    host/port/dbname with the admin connection but authenticates as PG_RO_USER
    (default ``copilot_ro``) with PG_RO_PASSWORD. The password is read from the
    environment only and is never logged or serialized.
    """

    host: str
    port: int
    dbname: str
    user: str
    password: str

    @classmethod
    def from_env(cls) -> ReadOnlyDatabaseSettings:
        return cls(
            host=os.getenv("PGHOST", "localhost"),
            port=int(os.getenv("PGPORT", "5432")),
            dbname=os.getenv("PGDATABASE", "olist_copilot"),
            user=os.getenv("PG_RO_USER", "copilot_ro"),
            password=os.getenv("PG_RO_PASSWORD", ""),
        )


@dataclass(frozen=True)
class LLMSettings:
    """Provider-independent LLM settings.

    Reads LLM_PROVIDER and then <PROVIDER>_API_KEY / <PROVIDER>_MODEL /
    <PROVIDER>_BASE_URL, so adding a provider needs no config changes.
    The API key is never logged or serialized.
    """

    provider: str
    api_key: str
    model: str
    base_url: str

    @classmethod
    def from_env(cls) -> LLMSettings:
        provider = os.getenv("LLM_PROVIDER", "groq").strip().lower()
        prefix = provider.upper()
        return cls(
            provider=provider,
            api_key=os.getenv(f"{prefix}_API_KEY", ""),
            model=os.getenv(f"{prefix}_MODEL", ""),
            base_url=os.getenv(f"{prefix}_BASE_URL", ""),
        )


@dataclass(frozen=True)
class EmbeddingSettings:
    """Provider-independent embedding settings (Phase 4 RAG).

    Reads EMBEDDING_PROVIDER and then <PROVIDER>_EMBEDDING_MODEL. The API key and
    base URL fall back to the shared <PROVIDER>_API_KEY / <PROVIDER>_BASE_URL so a
    single Groq key for LLM generation is separate from the Gemini embedding key.
    A dedicated <PROVIDER>_EMBEDDING_API_KEY / _EMBEDDING_BASE_URL can override
    the shared <PROVIDER>_API_KEY / _BASE_URL for embeddings.

    The model is used verbatim; nothing here silently substitutes another model.
    The API key is never logged or serialized.
    """

    provider: str
    api_key: str
    model: str
    base_url: str

    @classmethod
    def from_env(cls) -> EmbeddingSettings:
        provider = os.getenv("EMBEDDING_PROVIDER", "gemini").strip().lower()
        prefix = provider.upper()
        api_key = (
            os.getenv(f"{prefix}_EMBEDDING_API_KEY")
            or os.getenv(f"{prefix}_API_KEY", "")
        )
        base_url = (
            os.getenv(f"{prefix}_EMBEDDING_BASE_URL")
            or os.getenv(f"{prefix}_BASE_URL", "")
        )
        return cls(
            provider=provider,
            api_key=api_key,
            model=os.getenv(f"{prefix}_EMBEDDING_MODEL", ""),
            base_url=base_url,
        )