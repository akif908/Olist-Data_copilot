# Streamlit analytics dashboard (Phase 9)

A user-facing dashboard built **on top of** the completed backend. The pipeline,
validator, read-only executor, RAG layer, analysis layer and knowledge base are
used unchanged — this is a presentation layer only.

## Run locally

```powershell
python -m pip install -r requirements-ui.txt
streamlit run streamlit_app.py
```

Open <http://localhost:8501>. The first render is fully offline: KPI tiles,
charts and their SQL come from `knowledge_base/sql_examples/verified_results.json`,
so no API key is needed just to browse the dashboard.

## Features

| Area | What it does |
|---|---|
| Conversational analytics | Chat panel asks natural-language questions through `run_pipeline()`; each answer appears in the transcript and updates the dashboard. |
| Generated SQL inspection | Every KPI, chart and answer carries its SQL. The **SQL** tab shows the original statement (never rewritten), validation/execution metadata, tables, metrics, token counts and timing. |
| Interactive result tables | Sortable/searchable `st.dataframe`, display-only date/category filters, row counts, truncation warning and CSV download. |
| KPI cards & visualizations | Four headline KPIs plus health metrics; charts are the backend's validated Plotly specs, themed for dark mode. Live answers replace the verified baselines. |
| RAG source transparency | The **RAG sources** tab lists retrieved chunk labels in rank order with type, source id, tables, metrics and the exact verified text from the local knowledge base. No second embedding call is made. |
| Query history | Session history of every question with status, rows, duration, SQL and error; load a past answer back into the dashboard, export CSV or clear. |
| Error handling | LLM/retrieval setup failures and pipeline statuses are converted to sanitized messages — no tracebacks, secrets or raw database errors reach the UI. |
| Deployment-ready config | Dark theme (`.streamlit/config.toml`), Docker image, secret injection from `st.secrets`, `requirements-ui.txt`, and a headless `AppTest` suite. |

## Layout

```
┌────────┬───────────────────────────────────────────┬──────────────────┐
│ rail   │ header · filters · KPIs · charts          │ AI Assistant     │
│ 🏠 📊  │ results / history / configuration views   │ chat transcript  │
│ 🕘 ⚙️  │                                           │ options · input  │
└────────┴───────────────────────────────────────────┴──────────────────┘
```

Filters are **display-only**: they apply to the rows already returned by a
verified query. Date presets are relative to the latest date present in the
result (not today), which keeps historical Olist data meaningful. The executed
SQL and its safety guarantees are never modified by a filter.

## Configuration

Local development reads `.env` through the existing `app/config.py`. In a hosted
deployment, supply the same names as environment variables or Streamlit secrets:

```
PGHOST PGPORT PGDATABASE PGUSER PGPASSWORD
PG_RO_USER PG_RO_PASSWORD
LLM_PROVIDER GROQ_API_KEY GROQ_MODEL
EMBEDDING_PROVIDER GEMINI_API_KEY GEMINI_EMBEDDING_MODEL
RAG_COLLECTION
```

`streamlit_app.py` copies `st.secrets` values into `os.environ` **before** the
backend modules are imported, so no backend change is needed. The
Configuration view displays non-secret runtime facts only (provider, model,
collection, host/db/role names and whether keys are present).

Supported providers remain exactly those of the backend: `groq` for generation
and `gemini` for embeddings. There is no local or automatic fallback.

The dashboard's custom CSS deliberately does **not** override `.block-container`
padding — that would place the title and rail icon under Streamlit's sticky top
bar. Header clearance is configured with `[theme] paddingTop` in
`.streamlit/config.toml`, which Streamlit adds on top of its own header height.

## Docker

```powershell
docker build -t olist-copilot-ui .
docker run --rm -p 8501:8501 `
  -e PGHOST=host.docker.internal `
  -e PGPORT=5432 `
  -e PGDATABASE=olist_copilot `
  -e PGUSER=postgres `
  -e PGPASSWORD=... `
  -e PG_RO_USER=copilot_ro `
  -e PG_RO_PASSWORD=... `
  -e LLM_PROVIDER=groq -e GROQ_API_KEY=... -e GROQ_MODEL=openai/gpt-oss-120b `
  -e EMBEDDING_PROVIDER=gemini -e GEMINI_API_KEY=... `
  -e GEMINI_EMBEDDING_MODEL=gemini-embedding-001 `
  -e RAG_COLLECTION=olist_knowledge_gemini_v1 `
  olist-copilot-ui
```

The image includes `chroma_db/` (the persisted Gemini index) and the knowledge
base. `.env` is excluded by `.dockerignore` — never bake credentials into an
image.

## Tests

```powershell
python -m pytest tests/test_streamlit_ui.py -q          # 9 offline UI tests
python -m pytest tests --ignore=tests/test_rag_live.py --ignore=tests/test_pipeline_live.py -q
```

The UI tests use `streamlit.testing.v1.AppTest` to render every view and to
inject a verified pipeline result. They make no LLM, embedding or database
calls. The backend's own live tests are unchanged.

## Notes / limits

- Query history is per browser session. For multi-user persistence, replace the
  session-state list with a shared store; the record shape in
  `app/ui/data.py::new_history_entry` is already serializable.
- The first dashboard render uses verified reference outputs, not live queries.
  Live data appears after the first question.
- Chart rendering is delegated to the backend spec; the UI only applies theme
  colors. Unsuitable results fall back to the formatted table, as designed.
