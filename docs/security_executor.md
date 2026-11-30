# Phase 5 Step 5 — Safe executor & sanitized audit logging

## Components

- `app/database/executor.py` — `execute_sql()` runs generated SQL through the
  dedicated read-only role only (`get_readonly_connection(read_only=True)`). The
  admin connection is never imported or used. Guardrails: read-only transaction,
  `SET LOCAL` timeouts (statement ≤ 10s, lock 5s, idle-in-txn 30s), hard row cap
  `MAX_ROWS = 1000`, `fetchmany(max_rows + 1)` for accurate truncation, caller
  `max_rows` clamped to the cap, rollback + reliable close on every path, no silent
  retry. Returns `ExecutionResult(columns, rows, row_count, truncated, max_rows,
  duration_ms, tables, status)`. Database errors raise `ExecutionError` with a
  SQLSTATE-derived code (`read_only_transaction`, `permission_denied`,
  `statement_timeout`, `undefined_table`, `undefined_column`, `connection_error`, …).
- `app/security/audit.py` — logger `copilot.audit`, one JSON object per event.

## 1. Audit sink (how events reach a real sink)

By default `copilot.audit` has **only a `NullHandler`** and `propagate=True`.
**No persistent audit log is written by default.** Events propagate to the root
logger and are emitted only if the application configures a real handler. This is
stated explicitly — persistence is not claimed while only a NullHandler exists.

To route events to a real sink:

```python
from app.security import audit
import logging

# console (stderr) sink:
audit.configure_audit_logging()

# or a persistent file sink:
audit.configure_audit_logging(logging.FileHandler("audit.log", encoding="utf-8"))
```

`configure_audit_logging(handler=None, level=INFO)` is idempotent (the same handler
is never added twice). Alternatively, `logging.basicConfig(...)` at application
startup captures the propagated records. Wiring a production sink is a
deployment/Step 6 concern; the executor already emits every outcome.

## 2. SQL redaction & fingerprinting

- `redact_sql_literals()` replaces string/number literals with `?` **and removes
  comments** (`tree.sql(comments=False)`), so comment-borne secrets cannot leak.
  Identifiers/tables/columns/functions remain for debugging.
- Malformed or unparseable SQL returns `<unparseable>` (empty → `<empty>`); the raw
  SQL is **never** echoed on any fallback path.
- `sql_fingerprint` is computed over the **redacted** SQL, so it is **stable across
  literal variations** (structurally identical queries share a fingerprint) and
  never depends on sensitive values.

## 3. Exception sanitization

- `sanitize_text()` redacts known environment secret values plus patterns: URLs /
  connection strings, `Bearer` tokens, `sk-…` keys, and `key=value` secrets
  (including env-style names like `PG_RO_PASSWORD=`).
- `sanitize_error()` additionally redacts **quoted segments** (`"…"` / `'…'`) that
  PostgreSQL echoes in error details (offending values, host, user). Used for all
  executor error messages and audit `error_message` fields. Verified against real
  paths: `invalid input syntax for type integer: "value"` → value redacted;
  connection failure → host/user redacted, password never echoed by PostgreSQL.
- Raw result rows are never logged; only counts and metadata.

**Limitation:** redaction is pattern + known-value + quoted-segment based. A bare,
unquoted secret in an unusual format that is neither a configured environment
value nor matches a pattern could survive in free text. Mitigations: literals and
comments are stripped from logged SQL, quoted values are stripped from errors, and
results are never logged.

## 4. Transaction & timeout isolation

- `execute_sql` exposes **no `read_only` override**; the connection is always opened
  read-only. Even with `validate=False`, writes fail (read-only txn / role grants).
- `statement_timeout_ms` is clamped to ≤ 10000ms; a caller cannot weaken it.
- A **fresh connection per request** (verified: distinct `pg_backend_pid()` across
  calls); connections are closed by the context manager on success and failure.
- Both success and failure paths roll back, leaving no open transaction.

## Tests

- `tests/test_executor.py` — 23 offline unit tests (clamping, truncation, rollback,
  admin isolation, audit sanitization).
- `tests/test_executor_live.py` — 12 live integration tests.
- `tests/test_security_review.py` — 27 focused review tests (23 offline + 4 live).

No PostgreSQL privileges, application data, or role configuration were modified.

---

# Phase 5 Step 6 — End-to-end pipeline integration

## Components

- `app/agent/pipeline.py` — `run_pipeline()` composes the complete path in one
  place: question → RAG retrieval (optional) → SQL generation → SQL validation
  → safe read-only execution → result formatting → audit events. Returns a
  frozen `PipelineResult` with `status ∈ {ok, unsupported, rejected, error}`.
  `format_result()` renders a human-readable report; error messages are already
  sanitized.
- `scripts/ask.py` — CLI front end over `run_pipeline`/`format_result`. The
  Phase 3 dev-only `--execute` path (admin `get_connection()` with manual
  `read_only=True`) was **removed**; generated SQL now reaches the database
  only through the safe executor. `--rag`/`--k`/`--max-rows`/`--list-models`
  unchanged in behavior.

## Security semantics of the integrated path

- **Validation is never bypassed.** The pipeline validates generated SQL
  before execution AND the executor re-validates even on this already-validated
  path (defense in depth). A rejected query is returned with status
  `rejected` and is never executed.
- **The admin connection is structurally excluded.** `pipeline.py` never
  imports any connection helper; execution goes only through
  `execute_sql()` → `get_readonly_connection(read_only=True)` as `copilot_ro`.
  Verified offline by `test_pipeline_module_never_imports_admin_connection`
  and `test_cli_module_has_no_admin_connection_or_raw_generator`.
- **Fail-closed everywhere.** Retrieval failure → `retrieval_unavailable`
  (LLM never called). LLM failure → `llm_error`. Invalid generation output →
  `generation_failed`. No retry with weaker restrictions anywhere; executor
  errors are surfaced once, sanitized.
- **Unsupported questions are reported honestly** (status `unsupported`,
  reason included, nothing executed) instead of guessed.
- **Audit coverage per stage** via `audit.audit_generation()` (new event type
  `generation`): ok / unsupported / error with sanitized messages, plus the
  executor's `execution` events and validator `validation` events. Question
  text is never written to the audit sink; result values are never logged.
- **Failure responses expose sanitized messages only** — no secrets, no raw
  database errors, no customer data.

## Known limitations (documented, not hidden)

- **Generator light guard (L1) rejects CTE-shaped SQL.** The Phase 3 guard
  requires the SQL root to start with `SELECT`, so a legitimate
  `WITH … SELECT` answer fails closed at generation (`generation_failed`).
  No verified example in the knowledge base starts with `WITH`; the L2
  validator itself supports CTEs. Candidate for relaxation in Phase 6.
- **Audit sink remains configurable, not guaranteed-persistent** (see Step 5
  section 1) — the pipeline emits events; production storage, retention and
  tamper protection are separate deployment concerns.
- **Pattern-based sanitization cannot guarantee removal of every possible
  secret representation** (Step 5 section 3). Raw SQL, results, and
  unrestricted tracebacks are never logged.
- **A passing test suite does not prove comprehensive security.** The live
  suite demonstrates the integrated path preserves Steps 1–5 guarantees under
  the tested scenarios only.
- **Provider migration complete (user-approved)**: OpenRouter is replaced by
  Groq for LLM generation only (`openai/gpt-oss-120b`) and Gemini for embeddings
  only (`gemini-embedding-001`, 768 dimensions). The SQL security controls are
  unchanged: L1/L2 validation, the dedicated `copilot_ro` role, the safe
  executor, the audit logger, and the fail-closed pipeline are untouched. No
  local embeddings or automatic provider fallback are permitted. The original
  `olist_knowledge` index is preserved unchanged as a rollback artifact; the
  evaluated `olist_knowledge_gemini_v1` collection is now the default via
  `RAG_COLLECTION` in `.env` (see `docs/rag.md`).
- **Groq rate-limit handling**: the free plan is limited to 30 RPM, 1K RPD, 8K
  TPM and 200K TPD for gpt-oss models. `GroqService` retries transient `429`,
  `5xx` and transport errors with exponential backoff (max 60s) and honours
  `Retry-After`; non-retryable 4xx fail fast. A `429` that exhausts retries is
  surfaced as a sanitized `llm_error`. In the live suite, an `llm_error` is
  reported as **BLOCKED (skipped)**, never a false pass; all other outcomes are
  genuine results and remain FAIL. Mocked tests cover 429 retry, `Retry-After`
  (including the 60s cap) and sanitized errors (`tests/test_groq.py`).
  Historical note: the old OpenRouter free tier returned HTTP 410 (embedding
  model end-of-life, 2026-11-23) and intermittent 429 before the migration.

## Tests

- `tests/test_pipeline.py` — 21 offline end-to-end tests (faked LLM/retriever/
  executor; real validator, allowlist, pipeline logic): ok path, unsupported,
  DML rejected at generation layer, adversarial SQL rejected by validator and
  never executed, fabricated tables, LLM failure sanitization, malformed model
  output, retrieval failure fail-closed, no-retry on execution error,
  `max_rows` validation, formatting for every status, admin-connection exclusion.
- `tests/test_ask_cli.py` — 4 offline CLI wiring tests (safe executor used,
  unsupported never executed, sanitized error printing, no admin import).
- `tests/test_pipeline_live.py` — 11 live tests (normal questions compared
  against `verified_results.json`, unsupported honesty, injection / pg_sleep /
  fabricated-column through the real model, audit coverage for success and
  failure, and a data-unchanged check). Includes a real RAG retrieval path using
  the Gemini collection.

**Verified cutover results (2026-11-30, Groq + Gemini):**

```
python -m pytest tests --ignore=tests/test_rag_live.py \
    --ignore=tests/test_pipeline_live.py -q     # 352 passed
python -m scripts.verify_rag_persistence        # PASSED (31 chunks, gemini-embedding-001)
python -m pytest tests/test_rag_live.py -m live -q  # 3 passed
python -m pytest tests/test_pipeline_live.py -m live -q  # 11 passed
python -m pytest tests/test_executor_live.py \
    tests/test_db_permissions_live.py \
    tests/test_sql_generation_live.py -q        # 47 passed
```