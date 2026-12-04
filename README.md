# Data Analyst Copilot — Verified SQL

An AI-powered data analyst that answers natural-language questions about the
[Olist Brazilian e-commerce dataset](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce)
with **verified** SQL: knowledge-grounded generation, structural validation,
read-only execution, and grounded analysis of the results.

A successful query is not automatically a correct answer. This project is built
around making every step inspectable, fail-closed, and grounded in data that was
actually verified against the live database.

---

## Contents

1. [Core principles](#1-core-principles)
2. [Tech stack and project status](#2-tech-stack-and-project-status)
3. [Architecture](#3-architecture)
   - [System map](#31-system-map)
   - [Layer responsibilities](#32-layer-responsibilities)
   - [Security layers L1–L4](#33-security-layers-l1l4)
   - [Database schema](#34-database-schema)
   - [Knowledge base and RAG index](#35-knowledge-base-and-rag-index)
   - [Streamlit dashboard structure](#36-streamlit-dashboard-structure)
4. [End-to-end workflow: one question](#4-end-to-end-workflow-one-question)
5. [Setup workflow](#5-setup-workflow)
6. [Operational workflows](#6-operational-workflows)
7. [Configuration and secrets](#7-configuration-and-secrets)
8. [Testing and verification](#8-testing-and-verification)
9. [Deployment](#9-deployment)
10. [Directory map](#10-directory-map)
11. [Known limitations](#11-known-limitations)
12. [Documentation index](#12-documentation-index)

---

## 1. Core principles

| Principle | How it is enforced |
|---|---|
| **No fabricated schema** | Schema metadata is built from live `pg_catalog` inspection and validated in both directions against curated descriptions. The SQL generator rejects tables that are not in that metadata. |
| **No guessed answers** | Questions outside the documented metric set (e.g. net revenue, profit) return `answerable=false` with a reason — never an invented query. |
| **Validation before execution** | A SQLGlot AST validator checks every generated statement before any database access. The safe executor re-validates it (defense in depth). |
| **Read-only by construction** | Generated SQL runs only through a dedicated `copilot_ro` role with SELECT-only grants, read-only transactions, timeouts and a row cap. The admin connection is never used by the pipeline. |
| **Fail closed** | Retrieval, LLM, validation or execution failures produce sanitized statuses. There is no retry with weaker restrictions and no silent provider fallback. |
| **Transparent provenance** | Every answer records its model, retrieved sources, SQL, tables, metrics, token usage, timing and audit events (with secrets and row data redacted). |
| **Additive phases** | Later phases consume earlier ones as stable contracts; the Streamlit UI never modifies the pipeline, validator, executor or knowledge base. |

---

## 2. Tech stack and project status

**Stack:** Python 3.11 · PostgreSQL 18 · psycopg 3 · SQLGlot 30.35.0 ·
ChromaDB · Groq chat completions (OpenAI-compatible HTTP) · Google Gemini
embeddings · pandas · Plotly-compatible specs · Streamlit · pytest · httpx ·
python-dotenv · Docker.

| Phase | Scope | Status |
|---|---|---|
| 1 | Environment & database foundation | Complete — schema, CSV import, verification |
| 2 | Database metadata & business knowledge | Complete — live-inspected metadata, glossary, verified examples |
| 3 | LLM integration & SQL generation | Complete — provider-independent LLM layer, anti-fabrication checks |
| 4 | RAG integration | Complete — persistent ChromaDB index, evaluated Gemini embeddings |
| 5 | SQL validation & safe execution | Complete — AST validator, `copilot_ro` role, audited executor, end-to-end pipeline |
| 6 | SQL error handling & correction | Planned |
| 7 | Result analysis & visualization | Complete — tables, KPIs, summaries, chart specs |
| 8 | Evaluation & benchmarking | Partial — retrieval evaluation complete; full benchmark planned |
| 9 | Streamlit frontend & dashboard | Complete — offline AppTest suite and verified baseline |
| 10 | Testing, deployment & documentation | Partial — Dockerfile, config and docs present; CI/CD not configured |

---

## 3. Architecture

### 3.1 System map

```mermaid
flowchart LR
    U[User question] --> UI[Streamlit dashboard<br/>app/ui + streamlit_app.py]
    UI --> P[run_pipeline<br/>app/agent/pipeline.py]
    CLI[scripts/ask.py] --> P

    subgraph Grounding
      R[Retriever<br/>app/rag/retriever.py]
      C[(ChromaDB<br/>chroma_db/)]
      E[Gemini embeddings<br/>app/rag/gemini.py]
      K[(Knowledge base<br/>schema + glossary + examples)]
    end

    P --> R
    R --> E
    R --> C
    K --> C

    subgraph Generation
      G[SQL generator<br/>app/agent/sql_generator.py]
      L[LLM factory + Groq service<br/>app/llm/]
    end
    P --> G
    G --> L
    G --> K

    subgraph Safety
      V[L2 SQLGlot validator<br/>app/security/sql_validator.py]
      A[Allowlist<br/>app/security/allowlist.py]
      X[L4 safe executor<br/>app/database/executor.py]
      RO[(PostgreSQL<br/>copilot_ro role)]
    end
    P --> V --> A
    P --> X --> RO
    V -.re-validates.-> X

    subgraph Presentation
      AN[Analysis layer<br/>app/analysis/]
      AU[Audit logger<br/>app/security/audit.py]
    end
    X --> AN --> UI
    P --> AU
    V --> AU
    X --> AU
```

### 3.2 Layer responsibilities

| Layer | Modules | Responsibility |
|---|---|---|
| Presentation | `streamlit_app.py`, `app/ui/*` | Chat, filters, KPI cards, tables, Plotly specs, SQL inspector, RAG source viewer, history, error rendering. Uses the backend through `app/ui/services.py`; no business logic is duplicated. |
| Orchestration | `app/agent/pipeline.py` | Composes retrieval → generation → validation → execution → analysis → audit into one fail-closed path. Returns a frozen `PipelineResult`. |
| Generation | `app/agent/sql_generator.py` | Builds grounded prompts, parses the model's JSON, rejects fabricated tables and non-SELECT output, records provenance. |
| LLM | `app/llm/base.py`, `groq.py`, `provider_factory.py` | Provider-independent `LLMService`; Groq is the registered chat provider with retry/backoff and sanitized errors. |
| RAG | `app/rag/*` | Chunking (31 units), Gemini embeddings (768-dim, task-aware), ingestion with model guards, read-only semantic retrieval with inspectable provenance. |
| Security | `app/security/*` | AST-based validation, schema allowlist derived from verified metadata, sanitized audit events. |
| Database | `app/database/*` | Two separate connections (admin for setup, `copilot_ro` for queries), safe executor with clamped timeouts and row cap, live schema inspection and metadata merging. |
| Analysis | `app/analysis/*` | Deterministic formatting, statistics, KPIs, grounded summaries and conservative Plotly chart specs with explicit table fallback. |
| Scripts | `scripts/*` | Data inspection, import, metadata build, SQL-example verification, RAG ingestion/verification/evaluation, read-only role setup and the CLI. |

### 3.3 Security layers L1–L4

```mermaid
flowchart TD
    Q[Generated SQL] --> L1[L1 generation guard<br/>single SELECT, real tables]
    L1 --> L2[L2 SQLGlot AST validation<br/>no DML/DDL, allowlisted tables<br/>+ columns, default-deny functions]
    L2 --> L3[L3 PostgreSQL role boundary<br/>copilot_ro: SELECT only on 7 tables<br/>read-only txn, timeouts, no TEMP]
    L3 --> L4[L4 safe executor<br/>fresh connection, SET LOCAL timeouts<br/>1000-row cap, rollback, audit]
    L4 --> R[Verified result]
    L1 -.fail.-> E[Sanitized error status]
    L2 -.fail.-> E
    L3 -.fail.-> E
    L4 -.fail.-> E
```

| Layer | Boundary | Key detail |
|---|---|---|
| L1 | Generation quality check | Rejects anything that is not a single `SELECT`, and any table name absent from verified metadata. Not a security boundary. |
| L2 | Static validation | Full AST walk: exactly one statement, SELECT/set-ops only; no DML/DDL, data-modifying CTEs, `SELECT INTO`, row locks, system catalogs or table functions; functions are default-deny; columns resolved with SQLGlot qualification. Original SQL is never rewritten. |
| L3 | Database privileges | `copilot_ro` is non-superuser with SELECT grants on exactly seven `public` tables, `default_transaction_read_only=on`, `statement_timeout=10s`, `lock_timeout=5s`, `idle_in_transaction_session_timeout=30s`; TEMPORARY revoked from PUBLIC. |
| L4 | Execution guardrails | Admin connection never imported; `SET LOCAL` timeouts clamped so callers cannot weaken them; `MAX_ROWS=1000` with `fetchmany(max+1)` truncation detection; rollback on every path; no silent retry; SQLSTATE mapped to distinguishable error codes. |

The audit logger (`copilot.audit`) emits JSON events with literals/comments
removed, stable fingerprints and redacted secrets. Question text and result rows
are never logged. By default it has only a `NullHandler`; a real sink must be
configured with `configure_audit_logging()`.

### 3.4 Database schema

PostgreSQL database `olist_copilot`. Seven tables imported from the Kaggle CSVs;
`sellers` and `geolocation` are profiled but intentionally deferred.

| Table | Rows | Grain |
|---|---:|---|
| `customers` | 99,441 | One order-side customer record (`customer_id`); `customer_unique_id` identifies the person (96,096 distinct) |
| `orders` | 99,441 | One order with lifecycle timestamps and final `order_status` |
| `order_items` | 112,650 | One unit of a product in an order; `price` + `freight_value` |
| `order_payments` | 103,886 | One payment transaction; `payment_value` includes freight |
| `order_reviews` | 99,224 | One review; PK is `(review_id, order_id)` because `review_id` alone repeats |
| `products` | 32,951 | One product; nullable category and attributes |
| `product_category_translation` | 71 | Portuguese → English category lookup (incomplete — always `LEFT JOIN`) |

```mermaid
erDiagram
    customers ||--o{ orders : customer_id
    orders ||--o{ order_items : order_id
    products ||--o{ order_items : product_id
    orders ||--o{ order_payments : order_id
    orders ||--o{ order_reviews : order_id
    product_category_translation ||..o{ products : "category name (no FK)"
```

Design notes: money is `numeric(10,2)`; timestamps have no time zone; source
column spellings (e.g. `product_name_lenght`) are preserved; the category lookup
is deliberately not an enforced FK; ZIP prefixes are integers so leading zeros
are lost as in the source. All details: `docs/schema.md`.

### 3.5 Knowledge base and RAG index

```mermaid
flowchart TD
    LIVE[(Live PostgreSQL)] --> INS[Schema inspector<br/>pg_catalog]
    DESC[Curated table_descriptions.json] --> MERGE[Metadata merge + validation]
    INS --> MERGE
    MERGE --> META[schema_metadata.json<br/>7 tables, 43 columns]
    GLOSE[glossary.json<br/>9 metrics + 2 unsupported] --> CH[Chunk builder<br/>31 chunks]
    EX[examples.json<br/>13 verified SQL examples] --> CH
    META --> CH
    CH --> EMB[Gemini embeddings<br/>768-dim, L2 normalized]
    EMB --> IDX[(ChromaDB collection<br/>olist_knowledge_gemini_v1)]
    VAL[verify_sql_examples.py] --> RES[verified_results.json]
    EX --> VAL
    LIVE --> VAL
```

- **Chunk types:** 7 schema, 9 metric, 2 unsupported-metric, 13 example.
- **Embedding model:** `gemini-embedding-001`, `output_dimensionality=768`,
  `RETRIEVAL_DOCUMENT` for ingestion and `RETRIEVAL_QUERY` for questions.
- **No silent switch:** model, provider and dimension are stored in collection
  metadata. Re-ingesting with a different model raises unless `reset=True`;
  retrieval refuses an index whose stored model/dimension differs.
- **Rollback artifact:** the old OpenRouter index `olist_knowledge` is preserved
  unchanged. Set `RAG_COLLECTION=olist_knowledge` to roll back; no index is
  deleted or reset.
- **Retrieval evaluation:** 16 paraphrased questions, Recall@K / Hit@K / MRR.
  Gemini: Recall@1 56.2%, Recall@3 87.5%, Recall@5 96.9%, Hit@5 100%, MRR 1.000.

### 3.6 Streamlit dashboard structure

```
┌────────┬───────────────────────────────────────────┬──────────────────┐
│ rail   │ header · display filters · KPI cards     │ AI Assistant     │
│ 🏠 📊  │ charts · results / history / config      │ chat transcript  │
│ 🕘 ⚙️  │                                           │ options · ask    │
└────────┴───────────────────────────────────────────┴──────────────────┘
```

The first render is offline: KPIs and charts come from verified result artifacts.
A live answer replaces them. UI options (RAG on/off, `k`, `max rows`) and display
filters never modify generated SQL or its safety guarantees. Full details:
`docs/streamlit_app.md`.

---

## 4. End-to-end workflow: one question

```mermaid
sequenceDiagram
    participant User
    participant UI as Chat / CLI
    participant P as run_pipeline
    participant R as Retriever (optional)
    participant G as SQL generator + LLM
    participant V as SQLGlot validator
    participant X as Safe executor (copilot_ro)
    participant A as Analysis + audit

    User->>UI: "Top five categories by revenue?"
    UI->>P: question, use_rag, k, max_rows
    opt RAG enabled
      P->>R: embed question, search top-k chunks
      R-->>P: scored chunks + labels
    end
    P->>G: grounded prompt (chunks or full KB)
    G->>G: parse JSON, reject fabricated tables/non-SELECT
    G-->>P: SQL + explanation + tables/metrics + sources
    P->>V: validate original SQL (L2)
    alt invalid
      V-->>P: SQLValidationError(code) → status "rejected"
    else valid
      P->>X: execute with role, timeouts, row cap
      X-->>P: columns, rows, truncated, duration
    end
    P->>A: audit generation / validation / execution
    A-->>UI: PipelineResult + AnalysisResult
    UI-->>User: SQL, table, KPIs, chart, sources, errors
```

### Step by step

1. **Question intake** — `scripts/ask.py` or the chat panel calls
   `services.ask()` → `run_pipeline(question, llm, retriever, k, max_rows)`.
2. **Retrieval (optional)** — with `--rag` / RAG grounding on, the question is
   embedded with Gemini and the top `k` chunks are taken from the active ChromaDB
   collection. Each chunk carries `type`, `source_id`, tables, metrics and a
   cosine similarity score.
3. **Generation** — `build_rag_prompt()` (or `build_prompt()` for the full KB)
   supplies verified context; the LLM must answer with exactly the documented
   JSON fields. A failed JSON parse gets one retry with a stricter reminder.
4. **Post-check** — `tables_used` must be real; answerable questions must yield
   a single `SELECT`; unanswerable ones must carry a reason.
5. **Honesty gate** — `answerable=false` returns status `unsupported`; nothing
   is executed.
6. **Validation (L2)** — structural AST checks, allowlist and column resolution.
   Rejection returns status `rejected` with a distinguishable code.
7. **Safe execution (L4)** — fresh `copilot_ro` connection, `SET LOCAL`
   timeouts, `fetchmany(max_rows+1)`, rollback, audit event. Database errors
   become sanitized `ExecutionError` codes.
8. **Analysis (Phase 7)** — `analyze_result()` builds a formatted table,
   statistics, KPIs, a factual summary and a validated chart spec. Unsuitable
   results fall back to the table with a reason.
9. **Presentation** — CLI prints a human-readable report; the dashboard shows
   the chat answer and updates the KPI/chart panels, results tabs and history.

### Failure paths

| Failure | Status / code | Behavior |
|---|---|---|
| Collection missing or model mismatch | `error` / `retrieval_unavailable` | LLM is never called; sanitized message |
| LLM outage or invalid JSON | `error` / `llm_error` or `generation_failed` | No fallback provider or model switch |
| Fabricated table / non-SELECT | `error` / `generation_failed` or `rejected` | Never reaches the database |
| Forbidden AST node, catalog access, bad column | `rejected` / specific code | SQL is displayed but never executed |
| Timeout, permission denied, bad SQLSTATE | `error` / mapped code | Rolled back, audited, sanitized, no retry |
| Unsupported metric (profit, net revenue) | `unsupported` | Reason returned, nothing executed |

---

## 5. Setup workflow

1. **Prerequisites:** Python 3.11, PostgreSQL 18 with database `olist_copilot`,
   a Groq API key and a Google Gemini API key.
2. **Environment:**
   ```powershell
   python -m venv .venv
   .venv\Scripts\Activate.ps1
   python -m pip install -r requirements-ui.txt   # or requirements.txt for backend only
   ```
3. **Credentials:** copy `.env.example` to `.env`, set PostgreSQL passwords and
   API keys. `.env` is gitignored — never commit it.
4. **Dataset:** place the nine Olist CSVs from Kaggle in `data/` (gitignored).
5. **Build the database and knowledge base:**
   ```powershell
   python -m scripts.inspect_data
   python -m scripts.import_data
   python -m scripts.build_metadata
   python -m scripts.verify_sql_examples
   python -m scripts.setup_readonly_user
   python -m scripts.ingest_knowledge
   ```
6. **Verify:**
   ```powershell
   python -m pytest
   python -m scripts.verify_rag_persistence
   ```
7. **Launch:**
   ```powershell
   python -m scripts.ask "How many orders are in the database?"
   streamlit run streamlit_app.py
   ```

---

## 6. Operational workflows

### Ask a question (CLI)

```powershell
python -m scripts.ask "How many orders are in the database?"
python -m scripts.ask "Top five categories by revenue?" --rag --analysis
python -m scripts.ask "Show order counts month by month" --analysis --table-style markdown
python -m scripts.ask --list-models
```

Generated SQL is displayed for review; execution always goes through the safe
executor. `--execute` no longer bypasses validation.

### Ask a question (dashboard)

1. Type a question (or click a sample chip) in the **AI Assistant** panel.
2. Set **RAG grounding**, **retrieved chunks (k)** and **max rows** in ⚙ Options.
3. Press **Ask** — the transcript shows the answer, explanation, SQL preview and
   retrieved-source count; the dashboard updates.
4. Use **📊 Results** to inspect the table, visualization, SQL provenance and
   ranked RAG sources; **🕘 History** to reload or export past answers.
5. Display-only date presets and category filters refine the visible rows
   without changing the executed SQL.

### Rebuild the knowledge base

```powershell
python -m scripts.build_metadata        # after schema or description changes
python -m scripts.verify_sql_examples   # after data or example changes
python -m scripts.ingest_knowledge      # after knowledge changes
python -m scripts.ingest_knowledge --reset  # only when switching embedding model
```

Ingestion is idempotent for the same model (upsert by chunk id) and prunes stale
ids. A model/dimension mismatch raises instead of mixing incomparable vectors.

### Evaluate retrieval

```powershell
python -m scripts.evaluate_retrieval
```

Results are written to `docs/rag_evaluation.md` / `docs/rag_evaluation_gemini.md`.

---

## 7. Configuration and secrets

All runtime settings come from environment variables loaded by `app/config.py`
from `.env` (local) or injected from `st.secrets` (deployment) before backend
import in `streamlit_app.py`.

| Variable | Purpose |
|---|---|
| `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, `PGPASSWORD` | Admin/import PostgreSQL connection (setup, inspection, import only) |
| `PG_RO_USER`, `PG_RO_PASSWORD` | Dedicated read-only role used for generated queries; `PG_RO_USER` defaults to `copilot_ro` |
| `LLM_PROVIDER`, `GROQ_API_KEY`, `GROQ_MODEL`, `GROQ_BASE_URL` | Chat generation; `LLM_PROVIDER` must be `groq` |
| `EMBEDDING_PROVIDER`, `GEMINI_API_KEY`, `GEMINI_EMBEDDING_MODEL` | Embeddings; provider must be `gemini` |
| `GEMINI_EMBEDDING_API_KEY`, `GEMINI_EMBEDDING_BASE_URL` | Optional embedding-only overrides |
| `RAG_COLLECTION` | Active ChromaDB collection; defaults to `olist_knowledge_gemini_v1` |

Notes:
- No secret is hard-coded, logged or serialized. Error messages are sanitized.
- The configured models are used verbatim — there is no automatic provider or
  model fallback. OpenRouter and local embeddings are not supported by the
  current factories, even though legacy variables remain in `.env.example` and
  an old OpenRouter collection is preserved as a rollback artifact.
- Provider endpoints: Groq `https://api.groq.com/openai/v1`, Gemini
  `https://generativelanguage.googleapis.com/v1beta`.
- Both HTTP clients use `trust_env=False` to avoid malformed Windows proxy
  settings. Transient 429/5xx/transport errors retry with backoff honouring
  `Retry-After`; non-retryable 4xx fail fast.

---

## 8. Testing and verification

```powershell
python -m pytest                            # full suite (includes live tests)
python -m pytest -m "not live"              # offline only
python -m pytest tests/test_streamlit_ui.py # dashboard AppTest suite
```

| Suite | Coverage |
|---|---|
| `test_database.py`, `test_metadata.py`, `test_sql_examples.py` | Live schema, FK/orphan checks, metadata validation, verified example outputs |
| `test_llm.py`, `test_groq.py` | Prompt building, JSON parsing, anti-fabrication, provider factory, 429 retry/sanitization |
| `test_rag.py`, `test_rag_live.py` | Chunking, Gemini API shape/task types/normalization, ingestion guards, retrieval, model mismatch |
| `test_sql_validator.py`, `test_security_review.py` | AST attacks, allowlist, catalog denial, audit redaction, fingerprinting |
| `test_executor.py`, `test_executor_live.py`, `test_db_permissions_live.py` | Row caps, timeouts, rollback, role isolation, live SQLSTATE denials |
| `test_pipeline.py`, `test_pipeline_live.py`, `test_ask_cli.py` | End-to-end statuses, admin-connection exclusion, sanitized failures, CLI wiring |
| `test_analysis_*.py` | Formatting, statistics, KPIs, summaries, five chart types, fallbacks |
| `test_streamlit_ui.py` | Offline AppTest render of every view, injected results, no API calls |

Backend guarantees are demonstrated by tests rather than assumed; a passing
suite does not prove security for untested scenarios.

---

## 9. Deployment

### Local dashboard

```powershell
python -m pip install -r requirements-ui.txt
streamlit run streamlit_app.py
```

Theme and server options live in `.streamlit/config.toml` (dark theme, purple
accent, port 8501, headless, no usage stats). `[theme] paddingTop` preserves
clearance under Streamlit's sticky header.

### Docker

```powershell
docker build -t olist-copilot-ui .
docker run --rm -p 8501:8501 `
  -e PGHOST=host.docker.internal -e PGDATABASE=olist_copilot `
  -e PGUSER=postgres -e PGPASSWORD=... `
  -e PG_RO_USER=copilot_ro -e PG_RO_PASSWORD=... `
  -e LLM_PROVIDER=groq -e GROQ_API_KEY=... -e GROQ_MODEL=openai/gpt-oss-120b `
  -e EMBEDDING_PROVIDER=gemini -e GEMINI_API_KEY=... `
  -e GEMINI_EMBEDDING_MODEL=gemini-embedding-001 `
  -e RAG_COLLECTION=olist_knowledge_gemini_v1 olist-copilot-ui
```

The image includes the knowledge base and `chroma_db/`; `.env` is excluded by
`.dockerignore`. Supply credentials through environment variables or secrets,
never baked into the image. On Streamlit Cloud, use App Secrets with the same
variable names — `streamlit_app.py` copies them into the environment at startup.

---

## 10. Directory map

```
streamlit_app.py        Dashboard entry point (secret injection + render)
app/
  config.py             Environment-backed settings; no hard-coded secrets
  agent/                Pipeline and grounded SQL generation
  llm/                  Abstract service, Groq implementation, provider factory
  rag/                  Chunking, Gemini embeddings, ingestion, retrieval
  security/             Validator, allowlist, sanitized audit logger
  database/             Connections, safe executor, schema inspection, metadata
  analysis/             Formatting, stats, KPIs, summaries, chart specs
  ui/                   Streamlit layer (data, charts, theme, services, view)
data/                   Raw Olist CSVs (gitignored)
db/                     schema.sql and read-only role template
knowledge_base/         Verified metadata, glossary, examples, eval set
scripts/                CLI and maintenance utilities
docs/                   Inspection, schema, RAG, security, UI documentation
tests/                  Offline and live pytest suites
chroma_db/              Persisted ChromaDB index (gitignored, included in image)
.streamlit/config.toml  Dashboard theme/server configuration
Dockerfile              Deployment image
requirements.txt        Backend dependencies
requirements-ui.txt     Dashboard dependencies (includes backend)
```

---

## 11. Known limitations

- **L1 CTE guard:** a legitimate `WITH … SELECT` answer is rejected at generation
  time because the quality check requires the statement to start with `SELECT`.
  The L2 validator itself supports CTEs. Candidate for Phase 6.
- **Audit persistence:** the logger ships with a `NullHandler`; a real sink must
  be configured by the deployment.
- **Sanitization:** pattern- and known-value-based redaction cannot guarantee
  removal of every possible secret representation, though raw SQL, results and
  tracebacks are never logged.
- **Catalog visibility:** `copilot_ro` can read PostgreSQL system catalogs at the
  database level; catalog access is blocked by L2 validation, not by grants.
- **Session-only history:** dashboard history lives in Streamlit session state;
  replace it with a shared store for multi-user persistence.
- **Display filters:** date/category filters operate on already-returned rows;
  they cannot fetch more rows from the database.
- **Retrieval:** semantic-only (no hybrid/BM25 or reranking); a secondary table
  chunk can fall outside top-k for broad schema questions.
- **Metrics:** no refund, cost or fee fields exist, so net revenue and profit are
  explicitly unsupported.

---

## 12. Documentation index

| Document | Topic |
|---|---|
| `docs/data_inspection.md` | Source CSV profiling and verified relationship checks |
| `docs/schema.md` | Relational schema, ER diagram and design decisions |
| `docs/import_verification.md` | Row counts, FK checks and column types |
| `docs/metadata.md` | Metadata build pipeline and validation rules |
| `docs/business_glossary.md` | Metric definitions, filters and caveats |
| `docs/sql_examples.md` | Verified SQL example library with real outputs |
| `docs/rag.md` | RAG architecture, providers, persistence and migration |
| `docs/rag_evaluation.md`, `docs/rag_evaluation_gemini.md` | Retrieval evaluation results |
| `docs/security_executor.md` | Safe executor, audit redaction and pipeline integration |
| `docs/security_permission_tests.md` | Live read-only role permission isolation |
| `docs/results_visualization.md` | Tables, KPIs, summaries, chart specs and fallback |
| `docs/streamlit_app.md` | Dashboard features, configuration, Docker and tests |
