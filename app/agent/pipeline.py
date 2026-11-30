"""End-to-end application pipeline (Phase 5, Step 6).

Composes the complete path in one place:

    natural-language question -> RAG retrieval -> SQL generation -> SQL
    validation (L2) -> safe read-only execution (L4) -> result formatting ->
    audit events.

Security semantics (verified by tests/test_pipeline.py and live tests):

* the production path NEVER bypasses SQL validation — the pipeline validates,
  and the safe executor re-validates even on this already-validated path
  (defense in depth);
* generated SQL is executed ONLY through the safe executor (dedicated read-only
  role); the admin connection is never used by this module;
* failures fail closed: no retry with weaker restrictions, no silent degraded
  generation, no fallback execution of unvalidated SQL;
* failure responses carry sanitized messages only (no secrets, no raw database
  errors, no customer data);
* every stage outcome is audited; question text is never written to the audit
  sink.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.agent.sql_generator import (
    KnowledgeBase,
    SQLGenerationError,
    generate_sql,
)
from app.database.executor import MAX_ROWS, ExecutionError, execute_sql
from app.llm.base import LLMError
from app.rag.retriever import RetrievalError
from app.security import audit
from app.security.allowlist import SchemaAllowlist
from app.security.sql_validator import SQLValidationError, validate_sql

if TYPE_CHECKING:  # typing only; concrete services come from the caller
    from app.llm.base import LLMService


@dataclass(frozen=True)
class PipelineResult:
    """Outcome of one end-to-end request (error messages are sanitized)."""

    question: str
    status: str            # "ok" | "unsupported" | "rejected" | "error"
    model: str = ""
    explanation: str = ""
    sql: str | None = None  # generated SQL (display only; executed only when ok)
    tables_used: tuple[str, ...] = ()
    metrics_used: tuple[str, ...] = ()
    unsupported_reason: str | None = None
    retrieval_sources: tuple[str, ...] = ()
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    columns: tuple[str, ...] = ()
    rows: tuple[tuple, ...] = ()
    row_count: int = 0
    truncated: bool = False
    max_rows: int | None = None
    duration_ms: float | None = None
    error_code: str | None = None
    error_message: str | None = None


def run_pipeline(
    question: str,
    llm: "LLMService",
    retriever=None,
    kb: KnowledgeBase | None = None,
    k: int = 8,
    max_rows: int = MAX_ROWS,
    allowlist: SchemaAllowlist | None = None,
) -> PipelineResult:
    """Run the full pipeline. Never executes unvalidated or unsafe SQL."""
    if not isinstance(max_rows, int) or max_rows < 1:
        raise ValueError("max_rows must be a positive integer")
    allowlist = allowlist or SchemaAllowlist.load()

    # 1. Retrieval + generation (generate_sql performs the single retrieval).
    try:
        gen = generate_sql(question, llm, kb=kb, retriever=retriever, k=k)
    except RetrievalError as exc:
        audit.audit_generation(
            question=question, status="error",
            error_code="retrieval_unavailable", error_message=str(exc),
        )
        return PipelineResult(
            question=question, status="error",
            error_code="retrieval_unavailable",
            error_message=audit.sanitize_error(str(exc)),
        )
    except LLMError as exc:
        audit.audit_generation(
            question=question, status="error", error_code="llm_error",
            error_message=str(exc),
        )
        return PipelineResult(
            question=question, status="error", error_code="llm_error",
            error_message=audit.sanitize_error(str(exc)),
        )
    except SQLGenerationError as exc:
        audit.audit_generation(
            question=question, status="error", error_code="generation_failed",
            error_message=str(exc),
        )
        return PipelineResult(
            question=question, status="error", error_code="generation_failed",
            error_message=audit.sanitize_error(str(exc)),
        )

    common = dict(
        question=question, model=gen.model, explanation=gen.explanation,
        tables_used=gen.tables_used, metrics_used=gen.metrics_used,
        retrieval_sources=gen.retrieved_sources,
        prompt_tokens=gen.prompt_tokens, completion_tokens=gen.completion_tokens,
    )

    # 2. Unsupported questions are reported honestly, never guessed.
    if not gen.answerable:
        audit.audit_generation(
            question=question, status="unsupported", model=gen.model,
            tables=gen.tables_used, error_message=gen.unsupported_reason,
        )
        return PipelineResult(
            status="unsupported", unsupported_reason=gen.unsupported_reason, **common
        )

    # 3. Validation (L2). A rejected query is NEVER executed.
    #    (Generation itself succeeded — audit it; sql is stored redacted.)
    audit.audit_generation(
        question=question, status="ok", model=gen.model,
        tables=gen.tables_used, sql=gen.sql,
    )
    try:
        validated = validate_sql(gen.sql, allowlist)
    except SQLValidationError as exc:
        audit.audit_validation(
            sql=gen.sql, status="rejected",
            error_code=exc.code, error_message=exc.reason,
        )
        return PipelineResult(
            status="rejected", sql=gen.sql,
            error_code=exc.code, error_message=exc.reason, **common
        )

    # 4. Safe execution (L4, re-validates internally; the admin connection is
    #    never involved). Errors are already audited and sanitized by the
    #    executor; there is no retry with weaker restrictions.
    try:
        ex = execute_sql(gen.sql, max_rows=max_rows, validate=True, allowlist=allowlist)
    except ExecutionError as exc:
        return PipelineResult(
            status="error", sql=gen.sql,
            error_code=exc.code, error_message=exc.message, **common
        )

    return PipelineResult(
        status="ok", sql=ex.sql, columns=ex.columns, rows=ex.rows,
        row_count=ex.row_count, truncated=ex.truncated, max_rows=ex.max_rows,
        duration_ms=ex.duration_ms, **common
    )


def format_result(result: PipelineResult) -> str:
    """Human-readable rendering. Error messages are already sanitized."""
    lines = [f"Question: {result.question}"]
    if result.model:
        tok = ""
        if result.prompt_tokens is not None:
            tok = f" | tokens: {result.prompt_tokens} in / {result.completion_tokens} out"
        lines.append(f"Model: {result.model}{tok}")
    if result.retrieval_sources:
        lines.append(f"RAG: {len(result.retrieval_sources)} retrieved sources")
        for src in result.retrieval_sources:
            lines.append(f"  - {src}")
    lines.append("-" * 70)

    if result.status == "unsupported":
        lines.append("NOT ANSWERABLE from this database.")
        lines.append(f"Reason: {result.unsupported_reason}")
        return "\n".join(lines)

    if result.status == "error":
        lines.append(f"Pipeline error [{result.error_code}]: {result.error_message}")
        return "\n".join(lines)

    if result.status == "rejected":
        lines.append("Generated SQL was REJECTED by validation and was NOT executed.")
        lines.append(f"Reason [{result.error_code}]: {result.error_message}")
        if result.sql:
            lines.append("\nRejected SQL (not executed):")
            lines.append(result.sql)
        return "\n".join(lines)

    lines.append(f"Explanation: {result.explanation}")
    lines.append(f"Tables used: {', '.join(result.tables_used)}")
    if result.metrics_used:
        lines.append(f"Metrics applied: {', '.join(result.metrics_used)}")
    lines.append("\nExecuted SQL (validated, read-only):")
    lines.append(result.sql or "")
    lines.append("")
    lines.append(" | ".join(result.columns))
    for row in result.rows:
        lines.append(" | ".join(str(v) for v in row))
    note = f"({result.row_count} row(s) shown"
    if result.max_rows is not None:
        note += f", max {result.max_rows}"
    if result.truncated:
        note += " — TRUNCATED, more rows available"
    note += ")"
    lines.append(note)
    return "\n".join(lines)