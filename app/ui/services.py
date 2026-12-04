"""Backend adapters for the Streamlit UI.

Only calls the completed pipeline / analysis modules; no backend logic is
duplicated or modified. All errors are converted into sanitized PipelineResult
objects so the UI never renders raw exceptions or secrets.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.agent.pipeline import PipelineResult, run_pipeline
from app.analysis.analysis import AnalysisResult, analyze_result
from app.config import (
    ACTIVE_RAG_COLLECTION,
    DatabaseSettings,
    EmbeddingSettings,
    LLMSettings,
    ReadOnlyDatabaseSettings,
)
from app.llm.provider_factory import create_llm_service
from app.rag.retriever import Retriever
from app.security import audit


@dataclass(frozen=True)
class QueryResponse:
    result: PipelineResult
    analysis: AnalysisResult | None
    rag_used: bool
    collection: str | None


def _configuration_error(question: str, error: BaseException, stage: str) -> QueryResponse:
    """Convert a setup failure into a sanitized, UI-safe pipeline result."""
    message = audit.sanitize_error(str(error).strip().splitlines()[0] if str(error).strip() else "")
    result = PipelineResult(
        question=question,
        status="error",
        error_code=stage,
        error_message=message or f"{stage}: service could not be initialized",
    )
    return QueryResponse(result=result, analysis=None, rag_used=False, collection=None)


def ask(
    question: str,
    *,
    use_rag: bool = False,
    k: int = 8,
    max_rows: int = 100,
) -> QueryResponse:
    """Run one natural-language question through the verified backend."""
    question = (question or "").strip()
    if not question:
        return _configuration_error(question, ValueError("empty question"), "invalid_input")

    try:
        llm = create_llm_service()
    except Exception as exc:  # LLMError and any config surprise
        return _configuration_error(question, exc, "llm_unavailable")

    retriever: Retriever | None = None
    collection: str | None = None
    if use_rag:
        try:
            retriever = Retriever()
            collection = retriever.collection_name
        except Exception as exc:  # RetrievalError / missing index
            return _configuration_error(question, exc, "retrieval_unavailable")

    try:
        result = run_pipeline(
            question, llm, retriever=retriever, k=k, max_rows=max_rows
        )
    except Exception as exc:
        # run_pipeline already sanitizes expected failures; this is a last
        # safety net so the UI never leaks a traceback.
        return _configuration_error(question, exc, "pipeline_error")

    return QueryResponse(
        result=result,
        analysis=analyze_result(result),
        rag_used=bool(retriever),
        collection=collection,
    )


def backend_status() -> dict[str, Any]:
    """Return non-secret configuration facts for the status panel."""
    llm = LLMSettings.from_env()
    emb = EmbeddingSettings.from_env()
    admin = DatabaseSettings.from_env()
    ro = ReadOnlyDatabaseSettings.from_env()
    return {
        "LLM provider": llm.provider or "(unset)",
        "LLM model": llm.model or "(unset)",
        "LLM key configured": "yes" if llm.api_key else "no",
        "Embedding provider": emb.provider or "(unset)",
        "Embedding model": emb.model or "(unset)",
        "Embedding key configured": "yes" if emb.api_key else "no",
        "RAG collection": ACTIVE_RAG_COLLECTION,
        "Database": f"{admin.host}:{admin.port}/{admin.dbname}",
        "Admin role": admin.user,
        "Query role": ro.user,
        "Read-only role key configured": "yes" if ro.password else "no",
    }
