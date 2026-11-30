"""Phase 7 — result analysis and visualization.

Pure, dependency-free analysis of verified query results:

    formatting   column-kind inference and date/currency/percent formatting
    tables       structured, formatted tables with explicit empty handling
    stats        summary statistics and KPI extraction
    summary      deterministic analytical summaries grounded in result data
    charts       automatic chart recommendation + Plotly-compatible JSON specs
    analysis     orchestration over a PipelineResult, with table fallback

Nothing in this package executes SQL or contacts an external service. Chart
specifications are plain JSON-compatible dicts for the Phase 9 UI to render.
"""
