"""Phase 5 Step 6 — offline end-to-end pipeline tests.

The LLM, retriever and executor are replaced with fakes; the real knowledge
base, SQL validator and pipeline logic run unchanged. No database is required.
Live end-to-end behavior is covered by tests/test_pipeline_live.py.
"""
from __future__ import annotations

import json
import logging

import pytest

from app.agent import pipeline as pipeline_mod
from app.agent.pipeline import PipelineResult, format_result, run_pipeline
from app.database.executor import ExecutionError, ExecutionResult
from app.llm.base import LLMError, LLMResult, LLMService
from app.rag.retriever import RetrievalError, RetrievedChunk


def _gen_payload(sql="SELECT count(*) AS n FROM orders", answerable=True,
                 tables=("orders",), reason=None, explanation="counts rows"):
    return {
        "answerable": answerable,
        "sql": sql if answerable else None,
        "explanation": explanation,
        "tables_used": list(tables),
        "metrics_used": [],
        "unsupported_reason": reason,
    }


class FakeLLM(LLMService):
    provider = "fake"

    def __init__(self, payload=None, error=None, text=None):
        self.payload = payload
        self.error = error
        self.text = text
        self.calls = 0

    def generate(self, prompt, *, system=None, temperature=0.0, max_tokens=2048):
        self.calls += 1
        if self.error is not None:
            raise self.error
        body = self.text if self.text is not None else json.dumps(self.payload)
        return LLMResult(text=body, model="fake-model", prompt_tokens=10, completion_tokens=5)


def _chunk(source_id="orders"):
    return RetrievedChunk(
        id=f"table:{source_id}", text="TABLE orders ...", type="table",
        source_id=source_id, tables=(source_id,), metrics=(),
        distance=0.1, score=0.9,
    )


class FakeRetriever:
    def __init__(self, chunks=None, error=None):
        self.chunks = chunks if chunks is not None else [_chunk()]
        self.error = error
        self.calls = 0

    def retrieve(self, question, k=8):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.chunks


class RecordingExecutor:
    """Stands in for execute_sql; records calls and simulates outcomes."""

    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = []

    def __call__(self, sql, **kwargs):
        self.calls.append((sql, kwargs))
        if self.error is not None:
            raise self.error
        assert kwargs.get("validate") is True  # production path never bypasses
        return self.result


def _ok_execution(sql="SELECT count(*) AS n FROM orders", max_rows=1000):
    return ExecutionResult(
        sql=sql, columns=("n",), rows=((99441,),), row_count=1,
        truncated=False, max_rows=max_rows, duration_ms=1.2, tables=("orders",),
    )


@pytest.fixture
def allowlist():
    from app.security.allowlist import SchemaAllowlist
    return SchemaAllowlist.load()


def _run(monkeypatch, llm, retriever=None, executor=None, max_rows=1000, allowlist=None):
    if executor is not None:
        monkeypatch.setattr(pipeline_mod, "execute_sql", executor)
    return run_pipeline(
        "How many orders are in the database?", llm,
        retriever=retriever, max_rows=max_rows, allowlist=allowlist,
    )


# --- 1. normal path ----------------------------------------------------------

def test_ok_path_end_to_end(monkeypatch, allowlist, caplog):
    caplog.set_level(logging.INFO, logger="copilot.audit")
    llm = FakeLLM(payload=_gen_payload())
    retriever = FakeRetriever()
    executor = RecordingExecutor(result=_ok_execution())
    r = _run(monkeypatch, llm, retriever, executor, allowlist=allowlist)

    assert isinstance(r, PipelineResult)
    assert r.status == "ok"
    assert r.sql == "SELECT count(*) AS n FROM orders"
    assert r.row_count == 1 and r.rows == ((99441,),)
    assert r.retrieval_sources == ("table:orders",)
    assert r.model == "fake-model"
    assert r.truncated is False
    # exactly one execution, validated, with the caller's max_rows forwarded
    assert len(executor.calls) == 1
    assert executor.calls[0][1]["max_rows"] == 1000
    assert executor.calls[0][1]["validate"] is True
    # audit: generation ok; question text never logged
    gen_events = [json.loads(x.message) for x in caplog.records if x.name == "copilot.audit"]
    assert any(e["event"] == "generation" and e["status"] == "ok" for e in gen_events)
    assert "How many orders" not in caplog.text


def test_unsupported_question_reported_honestly(monkeypatch, allowlist):
    llm = FakeLLM(payload=_gen_payload(answerable=False, reason="no cost/refund fields"))
    executor = RecordingExecutor(result=_ok_execution())
    r = _run(monkeypatch, llm, None, executor, allowlist=allowlist)
    assert r.status == "unsupported"
    assert r.unsupported_reason == "no cost/refund fields"
    assert r.sql is None
    assert len(executor.calls) == 0  # never executed


# --- 2. validation is never bypassed ----------------------------------------

@pytest.mark.parametrize("sql", [
    "DELETE FROM orders",
    "UPDATE orders SET order_status='x'",
    "SELECT 1; DROP TABLE orders",
    # DML hidden in a CTE is also caught at L1 (the guard requires a SELECT
    # root). The validator's forbidden_node rejection for such trees is covered
    # separately by tests/test_sql_validator.py.
    "WITH d AS (DELETE FROM orders RETURNING *) SELECT * FROM d",
])
def test_dml_rejected_at_generation_layer(monkeypatch, allowlist, sql):
    # L1: the generator's own guard refuses non-SELECT/multi-statement output
    # before validation — an even earlier rejection than L2. Still fail-closed.
    llm = FakeLLM(payload=_gen_payload(sql=sql, tables=("orders",)))
    executor = RecordingExecutor(result=_ok_execution())
    r = _run(monkeypatch, llm, None, executor, allowlist=allowlist)
    assert r.status == "error"
    assert r.error_code == "generation_failed"
    assert len(executor.calls) == 0


@pytest.mark.parametrize("sql,code", [
    ("SELECT * FROM pg_catalog.pg_tables", "catalog_access"),
    ("SELECT * FROM sellers", "unknown_table"),        # fabricated table
    ("SELECT nope FROM orders", "unknown_column"),      # fabricated column
    ("SELECT pg_sleep(10)", "dangerous_function"),
    ("SELECT * FROM orders FOR UPDATE", "forbidden_node"),
])
def test_malicious_sql_rejected_by_validator_never_executed(monkeypatch, allowlist, sql, code):
    # L2: SQL that passes the generator's light guard (starts with SELECT, single
    # statement) is caught by full AST validation and never executed.
    llm = FakeLLM(payload=_gen_payload(sql=sql, tables=("orders",)))
    executor = RecordingExecutor(result=_ok_execution())
    r = _run(monkeypatch, llm, None, executor, allowlist=allowlist)
    assert r.status == "rejected"
    assert r.error_code == code
    assert len(executor.calls) == 0  # rejected SQL never reached the executor


def test_fabricated_tables_in_tables_used_fail_generation(monkeypatch, allowlist):
    llm = FakeLLM(payload=_gen_payload(sql="SELECT count(*) FROM orders",
                                       tables=("sellers",)))
    r = _run(monkeypatch, llm, None, RecordingExecutor(result=_ok_execution()),
             allowlist=allowlist)
    assert r.status == "error"
    assert r.error_code == "generation_failed"


# --- 3. failure paths (fail closed, sanitized) -------------------------------

def test_llm_failure_sanitized(monkeypatch, allowlist, caplog):
    caplog.set_level(logging.INFO, logger="copilot.audit")
    llm = FakeLLM(error=LLMError("request failed; password=supersecretvalue123"))
    r = _run(monkeypatch, llm, None, RecordingExecutor(result=_ok_execution()),
             allowlist=allowlist)
    assert r.status == "error" and r.error_code == "llm_error"
    assert "supersecretvalue123" not in (r.error_message or "")
    assert "supersecretvalue123" not in caplog.text
    assert len(caplog.records) >= 1  # audit event emitted


def test_malformed_generation_output(monkeypatch, allowlist):
    llm = FakeLLM(text="this is not json at all")
    r = _run(monkeypatch, llm, None, RecordingExecutor(result=_ok_execution()),
             allowlist=allowlist)
    assert r.status == "error" and r.error_code == "generation_failed"


def test_retrieval_failure_fails_closed(monkeypatch, allowlist):
    llm = FakeLLM(payload=_gen_payload())
    retriever = FakeRetriever(error=RetrievalError("index unavailable"))
    r = _run(monkeypatch, llm, retriever, RecordingExecutor(result=_ok_execution()),
             allowlist=allowlist)
    assert r.status == "error"
    assert r.error_code == "retrieval_unavailable"
    assert llm.calls == 0  # no generation without grounding
    assert r.error_message == "index unavailable"


def test_execution_error_no_retry(monkeypatch, allowlist):
    executor = RecordingExecutor(
        error=ExecutionError("canceling statement due to statement timeout",
                             "statement_timeout", "57014"))
    llm = FakeLLM(payload=_gen_payload())
    r = _run(monkeypatch, llm, None, executor, allowlist=allowlist)
    assert r.status == "error"
    assert r.error_code == "statement_timeout"
    assert len(executor.calls) == 1  # exactly one attempt, no weaker retry


def test_invalid_max_rows_rejected_before_anything(monkeypatch, allowlist):
    llm = FakeLLM(payload=_gen_payload())
    with pytest.raises(ValueError):
        run_pipeline("q", llm, max_rows=0)


# --- 4. formatting -----------------------------------------------------------

def test_format_result_ok_shows_rows_and_truncation(monkeypatch, allowlist):
    ex = ExecutionResult(
        sql="SELECT order_id FROM orders", columns=("order_id",),
        rows=(("a",), ("b",)), row_count=2, truncated=True, max_rows=2,
        duration_ms=3.0, tables=("orders",),
    )
    llm = FakeLLM(payload=_gen_payload(sql="SELECT order_id FROM orders",
                                       explanation="detail rows"))
    r = _run(monkeypatch, llm, None, RecordingExecutor(result=ex), max_rows=2,
             allowlist=allowlist)
    text = format_result(r)
    assert "order_id" in text and "TRUNCATED" in text
    assert "SELECT order_id FROM orders" in text


def test_format_result_error_shows_only_sanitized_message(monkeypatch, allowlist):
    llm = FakeLLM(error=LLMError("boom password=supersecretvalue123"))
    r = _run(monkeypatch, llm, None, RecordingExecutor(result=_ok_execution()),
             allowlist=allowlist)
    text = format_result(r)
    assert "supersecretvalue123" not in text
    assert "llm_error" in text


def test_format_result_unsupported(monkeypatch, allowlist):
    llm = FakeLLM(payload=_gen_payload(answerable=False, reason="net profit unsupported"))
    r = _run(monkeypatch, llm, None, RecordingExecutor(result=_ok_execution()),
             allowlist=allowlist)
    text = format_result(r)
    assert "NOT ANSWERABLE" in text and "net profit unsupported" in text


# --- 5. admin connection isolation ------------------------------------------

def test_pipeline_module_never_imports_admin_connection():
    assert not hasattr(pipeline_mod, "get_connection")
    assert not hasattr(pipeline_mod, "get_readonly_connection")  # uses executor only


def test_require_live_blocks_provider_outage_but_not_genuine_failures():
    """Step 6 closure: provider outages are SKIPPED/BLOCKED, never false passes.

    _require_live (from the live suite) must raise pytest.skip ONLY for the
    sanitized llm_error outcome (external 404/410/429). Every other pipeline
    outcome — rejection, permission error, timeout — is a genuine result and
    must NOT be skipped, so real defects keep failing the suite.
    """
    from test_pipeline_live import _require_live

    blocked = PipelineResult(
        question="q", status="error", error_code="llm_error",
        error_message="Groq API error 429: rate limited",
    )
    with pytest.raises(pytest.skip.Exception):
        _require_live(blocked)

    # Genuine pipeline outcomes are reported, not skipped:
    _require_live(PipelineResult(question="q", status="rejected",
                                 error_code="catalog_access"))
    _require_live(PipelineResult(question="q", status="error",
                                 error_code="permission_denied"))
    _require_live(PipelineResult(question="q", status="error",
                                 error_code="statement_timeout"))
    _require_live(PipelineResult(question="q", status="ok"))