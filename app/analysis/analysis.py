"""Orchestrate Phase 7 analysis over a verified Phase 5 pipeline result.

The analysis layer is additive: it never changes SQL generation, validation or
execution. It only consumes results whose status is ``ok``; errors, rejections
and unsupported answers have no result grid to analyze and return ``None``.

All fallbacks are explicit and inspectable: chart failure is recorded in
``ChartResult.reason`` and the formatted table remains available.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.agent.sql_generator import KnowledgeBase
from app.agent.pipeline import PipelineResult
from app.analysis.charts import ChartResult, build_chart
from app.analysis.formatting import metric_units
from app.analysis.stats import KPI, ColumnStats, compute_statistics, extract_kpis
from app.analysis.summary import generate_summary
from app.analysis.tables import FormattedTable, build_table, render_table


@dataclass(frozen=True)
class AnalysisResult:
    """Structured presentation of a successful query result."""

    table: FormattedTable
    statistics: tuple[ColumnStats, ...]
    kpis: tuple[KPI, ...]
    summary: str
    chart: ChartResult

    @property
    def has_chart(self) -> bool:
        return self.chart.has_chart

    def render(self, *, style: str = "text", include_chart: bool = True) -> str:
        """Render the table, summary, KPIs and (if available) chart spec."""
        lines = [
            "=== FORMATTED RESULT ===",
            render_table(self.table, style=style),
            "",
            "=== ANALYTICAL SUMMARY ===",
            self.summary,
        ]
        if self.kpis:
            lines.extend(["", "=== KPIS ==="])
            lines.extend(f"- {k.label}: {k.value}" for k in self.kpis)
        lines.extend(["", "=== VISUALIZATION ==="])
        if self.chart.spec is not None:
            lines.append(f"Recommended chart: {self.chart.spec.chart_type.value}")
            if include_chart:
                lines.append(self.chart.spec.to_json())
        else:
            lines.append(f"Chart unavailable — {self.chart.reason}")
            lines.append("Fallback: the formatted table above is the authoritative result.")
        return "\n".join(lines)


def analyze_result(
    result: PipelineResult,
    *,
    kb: KnowledgeBase | None = None,
    question: str | None = None,
) -> AnalysisResult | None:
    """Build a full analysis for one successful pipeline result.

    ``kb`` may be injected in tests; by default the verified glossary supplies
    metric labels and units. Non-ok results return None (nothing to analyze).
    """
    if result.status != "ok":
        return None

    kb = kb or KnowledgeBase.load()
    glossary = kb.glossary
    metrics = {
        m["id"]: m.get("name", m["id"])
        for m in glossary.get("metrics", [])
        if isinstance(m, dict) and "id" in m
    }

    table = build_table(
        result.columns, result.rows,
        metrics_used=result.metrics_used,
        glossary=glossary,
        truncated=result.truncated,
        max_rows=result.max_rows,
    )
    # PipelineResult.rows are the raw Python values from the executor (the
    # FormattedTable keeps them separately as raw_rows beside display strings).
    stats = compute_statistics(result.columns, result.rows, table.kinds)
    kpis = extract_kpis(
        result.columns,
        result.rows,
        table.kinds,
        metrics_used=result.metrics_used,
        metric_labels=metrics,
        metric_units=metric_units(glossary),
    )
    chart = build_chart(table, question or result.question)
    summary = generate_summary(table, stats, kpis, explanation=result.explanation)
    return AnalysisResult(
        table=table, statistics=stats, kpis=kpis, summary=summary, chart=chart
    )
