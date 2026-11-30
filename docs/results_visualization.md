# Phase 7 — Results and Visualization

Phase 7 adds a pure analysis layer after safe execution. It never changes SQL
generation, validation or execution; it consumes only results whose pipeline
status is `ok`. Errors, rejections and unsupported answers return `None` from
`analyze_result` — there is no result grid to analyze.

## Capabilities

### Structured tables

`app/analysis/tables.py` builds a validated `FormattedTable` from raw result
columns/rows. Ragged rows, duplicate or missing column names are rejected
before rendering (`TableError`). Rendering supports aligned text and Markdown.

Formatting (`app/analysis/formatting.py`) is deterministic and locale-aware:

| Kind | Example | Rule |
|---|---|---|
| Currency | `R$ 1.258.681,34` | BRL from the verified glossary; Brazilian separators |
| Percent | `0,63%` | glossary rate metrics are already scaled to percent |
| Date / datetime | `2018-09-01` / `2018-09-01 13:45` | ISO 8601; `YYYY-MM` month keys recognized |
| Integer | `99.441` | Brazilian thousands separator |
| NULL | `—` | always explicit, never silently blank |

Column kinds are inferred from the column name, Python value types, and — when
the pipeline reports a single metric — the glossary unit. There is no silent
guess: ambiguous columns fall back to text rather than a fabricated type.

### KPIs and statistics

`app/analysis/stats.py` computes per-column count, nulls, distinct values,
min/max, mean, median and total from the raw values. Single-row scalar results
become KPIs labelled from the glossary (e.g. "Average order value (AOV)" with
unit "BRL per order"). Multi-row results produce measure totals; identifier
columns are excluded. Means preserve fractional digits even for integer columns.

### Analytical summaries

`app/analysis/summary.py` produces a short, factual summary from those verified
statistics plus the pipeline's own explanation. It reports key figures, ranges,
period covered, distinct counts, null counts and truncation caveats. It never
extrapolates, invents trends, or asserts causation.

### Charts and fallback

`app/analysis/charts.py` recommends one of five chart types and emits a
validated, Plotly-compatible JSON spec (`{"data": [...], "layout": {...}}`):

| Type | When |
|---|---|
| Line | time-ordered dimension plus a numeric measure |
| Area | same, when the question indicates a trend or cumulative series |
| Pie | small (≤8) breakdown with explicit share/composition intent and non-negative values |
| Bar | categorical dimension plus a numeric measure (default) |
| Scatter | two numeric measures |

Chart data uses **raw** numeric values; formatted BRL strings appear only in
labels and hover text. Recommendations are conservative and fail closed when
data is empty, single-column, all-null, or beyond the point caps (60 categorical
points, 1000 series points). A failed or unsuitable chart returns
`ChartResult(spec=None, reason=...)`; the formatted table remains authoritative.

No plotting library is required. The Phase 9 Streamlit UI can pass the spec
straight to Plotly.

## Usage

```powershell
# Default CLI output is unchanged; --analysis is opt-in.
python -m scripts.ask "Top five categories by revenue?" --rag --analysis
python -m scripts.ask "Show order counts month by month" --analysis --table-style markdown
```

Programmatic use:

```python
from app.agent.pipeline import run_pipeline
from app.analysis.analysis import analyze_result

result = run_pipeline(question, llm)
analysis = analyze_result(result)
if analysis is not None:
    print(analysis.render())
    spec = analysis.chart.spec          # None -> table fallback with reason
```

## Tests

34 offline tests in `tests/test_analysis_*.py` cover formatting, empty/ragged
results, statistics, KPI labels/units, summaries, all five chart types, JSON
serialization, validation failures, fallbacks, pipeline orchestration and CLI
wiring. No network or database is needed.

## Limitations

- Rule-based recommendation is deliberate and conservative; it does not attempt
  natural-language intent classification or multi-series charts.
- Chart specs are data, not rendered images; rendering belongs to the Phase 9 UI.
- Statistics over truncated results cover only the displayed rows, and the
  summary says so explicitly.
- A passing test suite does not prove every possible result shape is chartable;
  unsuitable shapes fall back to tables by design.
