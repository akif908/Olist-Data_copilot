"""Deterministic analytical summaries grounded only in result data (Phase 7).

The summary uses verified numbers from ``ColumnStats``/``KPI`` and the pipeline's
own explanation. It never extrapolates, invents trends, or states causation.
"""
from __future__ import annotations

from app.analysis.formatting import NUMERIC_KINDS, TEMPORAL_KINDS, ColumnKind
from app.analysis.stats import ColumnStats, KPI
from app.analysis.tables import FormattedTable


def generate_summary(
    table: FormattedTable,
    statistics: tuple[ColumnStats, ...],
    kpis: tuple[KPI, ...],
    *,
    explanation: str = "",
) -> str:
    """Build a short, factual analytical summary of a query result."""
    if table.is_empty:
        return "The query returned no rows; there is nothing to summarize."

    lines: list[str] = []
    if explanation:
        lines.append(f"Interpretation: {explanation}")
    lines.append(
        f"Result contains {table.row_count} row(s) across {len(table.columns)} column(s)."
    )

    if kpis:
        figures = "; ".join(f"{k.label}: {k.value}" for k in kpis[:5])
        lines.append(f"Key figures: {figures}.")

    for stat in statistics:
        if stat.kind in NUMERIC_KINDS and stat.count and stat.minimum is not None:
            line = (
                f"{stat.column}: {stat.count} value(s), range {stat.minimum} to "
                f"{stat.maximum}, mean {stat.mean}."
            )
            lines.append(line)
            break  # one measure line keeps the summary compact and factual

    for stat in statistics:
        if stat.kind in TEMPORAL_KINDS and stat.minimum is not None:
            lines.append(f"Period covered: {stat.minimum} to {stat.maximum}.")
            break
        if stat.kind is ColumnKind.TEXT and stat.distinct:
            lines.append(f"{stat.column}: {stat.distinct} distinct value(s) shown.")
            break

    nulls = [s for s in statistics if s.nulls]
    if nulls:
        detail = ", ".join(f"{s.column} ({s.nulls})" for s in nulls)
        lines.append(f"Null values present: {detail}.")

    if table.truncated:
        lines.append(
            "Results were truncated at the row cap; statistics cover only the "
            "displayed rows and may not represent the full result."
        )
    return "\n".join(lines)
