"""Live Phase 4 verification against the real Gemini embeddings API.

Skipped automatically when no Gemini API key is configured or the embedding
provider is not Gemini. Consumes a small amount of API quota (one ingestion
batch + a few queries). Verifies the real embedding dimension, document/query
embedding generation, and that retrieval surfaces the right knowledge.

This is a separate live test module; offline tests never make network calls.
"""
from __future__ import annotations

import pytest

from app.config import EmbeddingSettings
from app.rag.embedding_factory import create_embedding_service
from app.rag.embeddings import EmbeddingError
from app.rag.ingestion import ingest
from app.rag.retriever import Retriever

_settings = EmbeddingSettings.from_env()
pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        _settings.provider != "gemini" or not _settings.api_key,
        reason="no Gemini embedding API key configured in .env",
    ),
]


@pytest.fixture(scope="module")
def live_svc():
    return create_embedding_service()


@pytest.fixture(scope="module")
def live_retriever(tmp_path_factory, live_svc):
    d = tmp_path_factory.mktemp("chroma_live")
    try:
        ingest(embedding_service=live_svc, persist_dir=d,
               collection_name="live_kb", reset=True)
    except EmbeddingError as exc:
        pytest.skip(f"BLOCKED: Gemini embeddings API unavailable: {exc}")
    return Retriever(live_svc, persist_dir=d, collection_name="live_kb")


def test_live_document_and_query_embeddings(live_svc) -> None:
    docs = live_svc.embed(
        ["orders table with status", "average order value metric"],
        purpose="document",
    )
    query = live_svc.embed_one("what is the average order value?", purpose="query")
    assert len(docs) == 2
    assert len(docs[0]) == len(docs[1]) == len(query)
    # User-selected configuration: gemini-embedding-001 at 768 dimensions.
    assert live_svc.name == "gemini-embedding-001"
    assert len(query) == 768
    # Verify L2 normalization (documented requirement for truncated dimensions).
    assert sum(x * x for x in query) == pytest.approx(1.0, abs=1e-3)


def test_live_retrieval_aov(live_retriever) -> None:
    labels = [c.label() for c in live_retriever.retrieve(
        "What is the average order value?", k=3)]
    assert ("metric:average_order_value" in labels
            or "example:ex_average_order_value" in labels)


def test_live_retrieval_unsupported_profit(live_retriever) -> None:
    labels = [c.label() for c in live_retriever.retrieve("What is our net profit?", k=3)]
    assert any(lab.startswith("unsupported_metric:") for lab in labels)
