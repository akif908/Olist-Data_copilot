"""Pure data helpers for the analytics dashboard (no Streamlit imports).

The backend is treated as a stable contract: verified results, glossary and
chart specs are read from the existing artifacts / analysis modules, never
recomputed with separate business logic.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import pandas as pd

from app.agent.pipeline import PipelineResult
from app.agent.sql_generator import KnowledgeBase
from app.analysis.charts import ChartResult, build_chart
from app.analysis.formatting import (
    ColumnKind,
    format_value,
    infer_column_kind,
    metric_units,
)
from app.analysis.tables import build_table
from app.config import PROJECT_ROOT

KNOWLEDGE_DIR = PROJECT_ROOT / "knowledge_base"
VERIFIED_PATH = KNOWLEDGE_DIR / "sql_examples" / "verified_results.json"
EXAMPLES_PATH = KNOWLEDGE_DIR / "sql_examples" / "examples.json"

MAIN_KPI_IDS = (
    "ex_order_count",
    "ex_customer_count",
    "ex_average_order_value",
    "ex_delivered_orders",
)
MINI_KPI_IDS = (
    "ex_gross_item_value",
    "ex_freight_value",
    "ex_cancellation_rate",
    "ex_review_score",
)
BASELINE_CHART_IDS = ("ex_monthly_orders", "ex_revenue_by_category")


@dataclass(frozen=True)
class KpiCard:
    """One KPI tile with the SQL that produced it (for inspection)."""

    id: str
    label: str
    value: str
    raw: Any
    kind: ColumnKind
    sql: str
    unit: str = ""
    duration_ms: float | None = None


@dataclass(frozen=True)
class ChartPanel:
    """A chart plus its provenance: question, SQL and row/timing metadata."""

    id: str
    title: str
    question: str
    sql: str
    chart: ChartResult
    columns: tuple[str, ...] = ()
    rows: tuple[tuple[Any, ...], ...] = ()
    metrics: tuple[str, ...] = ()
    duration_ms: float | None = None

    @property
    def has_chart(self) -> bool:
        return self.chart.spec is not None


@dataclass(frozen=True)
class BaselineDashboard:
    """Verified, offline-ready dashboard content (no LLM/API calls)."""

    kpis: tuple[KpiCard, ...]
    mini_kpis: tuple[KpiCard, ...]
    charts: tuple[ChartPanel, ...]
    category_options: tuple[str, ...]
    generated_at: str | None = None


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _example_map(knowledge_dir: Path = KNOWLEDGE_DIR) -> dict[str, dict]:
    return {e["id"]: e for e in _load_json(knowledge_dir / "sql_examples" / "examples.json")["examples"]}


def _kpi_from_record(
    example_id: str,
    record: Mapping[str, Any],
    example: Mapping[str, Any],
    glossary: Mapping[str, Any],
) -> KpiCard | None:
    """Build a KPI tile from a verified result using backend formatting rules."""
    columns = list(record.get("columns") or [])
    rows = record.get("rows") or []
    if not columns or not rows:
        return None
    column = columns[0]
    value = rows[0][0] if isinstance(rows[0], (list, tuple)) and rows[0] else None
    if value is None:
        return None
    metrics = list(example.get("metrics") or [])
    kind = infer_column_kind(
        column,
        [value],
        metric_units=metric_units(glossary),
        metrics_used=metrics,
    )
    units = metric_units(glossary)
    labels = {m["id"]: m.get("name", m["id"]) for m in glossary.get("metrics", [])}
    label = labels.get(metrics[0], column.replace("_", " ").capitalize()) if metrics else column
    return KpiCard(
        id=example_id,
        label=label,
        value=format_value(value, kind),
        raw=value,
        kind=kind,
        sql=str(example.get("sql", "")),
        unit=units.get(metrics[0], "") if metrics else "",
        duration_ms=record.get("duration_ms"),
    )


def _chart_panel(
    example_id: str,
    record: Mapping[str, Any],
    example: Mapping[str, Any],
    glossary: Mapping[str, Any],
) -> ChartPanel | None:
    """Build a chart panel from a verified result using the backend chart rules."""
    columns = tuple(str(c) for c in (record.get("columns") or []))
    raw_rows = tuple(tuple(r) for r in (record.get("rows") or []))
    if not columns:
        return None
    table = build_table(
        columns,
        raw_rows,
        metrics_used=list(example.get("metrics") or []),
        glossary=dict(glossary),
    )
    chart = build_chart(table, str(example.get("question", "")))
    return ChartPanel(
        id=example_id,
        title=str(example.get("question", example_id)),
        question=str(example.get("question", "")),
        sql=str(example.get("sql", "")),
        chart=chart,
        columns=columns,
        rows=raw_rows,
        metrics=tuple(str(m) for m in (example.get("metrics") or [])),
        duration_ms=record.get("duration_ms"),
    )


def load_baseline(knowledge_dir: Path = KNOWLEDGE_DIR) -> BaselineDashboard:
    """Load verified reference KPIs and charts from the knowledge base.

    This is deliberately offline: the first render of the dashboard must not
    call the LLM or embedding APIs. Live questions replace these panels.
    """
    kb = KnowledgeBase.load(knowledge_dir)
    glossary = kb.glossary
    verified = _load_json(knowledge_dir / "sql_examples" / "verified_results.json")
    results = verified.get("results", {})
    examples = _example_map(knowledge_dir)

    def cards(ids: Iterable[str]) -> tuple[KpiCard, ...]:
        out: list[KpiCard] = []
        for eid in ids:
            record, example = results.get(eid), examples.get(eid)
            if record and example:
                card = _kpi_from_record(eid, record, example, glossary)
                if card is not None:
                    out.append(card)
        return tuple(out)

    charts: list[ChartPanel] = []
    for eid in BASELINE_CHART_IDS:
        record, example = results.get(eid), examples.get(eid)
        if record and example:
            panel = _chart_panel(eid, record, example, glossary)
            if panel is not None:
                charts.append(panel)

    category_options: list[str] = []
    for panel in charts:
        if panel.id != "ex_revenue_by_category":
            continue
        for row in panel.rows:
            if row and isinstance(row[0], str) and row[0] not in category_options:
                category_options.append(row[0])

    return BaselineDashboard(
        kpis=cards(MAIN_KPI_IDS),
        mini_kpis=cards(MINI_KPI_IDS),
        charts=tuple(charts),
        category_options=tuple(category_options),
        generated_at=verified.get("generated_at"),
    )


def kpis_from_analysis(analysis: Any | None) -> tuple[tuple[str, str, str], ...]:
    """Convert backend KPI objects to simple (label, value, unit) triples."""
    if analysis is None:
        return ()
    return tuple((k.label, k.value, k.unit) for k in analysis.kpis)


def panel_from_result(result: PipelineResult, analysis: Any | None) -> ChartPanel | None:
    """Build a chart panel from a live pipeline result and its analysis."""
    if result is None or result.status != "ok" or analysis is None or analysis.chart.spec is None:
        return None
    return ChartPanel(
        id=f"live:{result.sql[:40]}",
        title=analysis.chart.spec.recommendation.title,
        question=result.question,
        sql=result.sql or "",
        chart=analysis.chart,
        columns=tuple(result.columns),
        rows=tuple(result.rows),
        metrics=tuple(result.metrics_used),
        duration_ms=result.duration_ms,
    )


def result_to_dataframe(result: PipelineResult | None) -> pd.DataFrame:
    """Convert a verified result grid to a DataFrame (empty-safe)."""
    if result is None or result.status != "ok":
        return pd.DataFrame()
    return pd.DataFrame(list(result.rows), columns=list(result.columns))


def find_date_column(columns: Sequence[str], kinds: Sequence[ColumnKind]) -> str | None:
    """Pick the temporal column used by client-side date filters."""
    for name, kind in zip(columns, kinds):
        if kind in (ColumnKind.DATE, ColumnKind.DATETIME):
            return name
    for name in columns:
        if any(h in name.lower() for h in ("date", "month", "time", "year")):
            return name
    return None


def find_category_column(columns: Sequence[str], kinds: Sequence[ColumnKind]) -> str | None:
    """Pick a categorical column for the client-side category filter."""
    for name, kind in zip(columns, kinds):
        if kind is ColumnKind.TEXT and "category" in name.lower():
            return name
    for name, kind in zip(columns, kinds):
        if kind is ColumnKind.TEXT:
            return name
    return None


DATE_PRESETS = ("All", "7d", "30d", "90d", "MTD")
_PRESET_DAYS = {"7d": 7, "30d": 30, "90d": 90}


def apply_filters(
    df: pd.DataFrame,
    *,
    date_column: str | None = None,
    date_preset: str = "All",
    category_column: str | None = None,
    category: str = "All",
) -> tuple[pd.DataFrame, str]:
    """Apply display-only filters to a result set.

    Filters are relative to the LATEST date present in the data (not today),
    which keeps historical Olist data meaningful. SQL execution is untouched.
    """
    out = df
    notes: list[str] = []

    if date_column and date_column in out.columns and date_preset in _PRESET_DAYS:
        parsed = pd.to_datetime(out[date_column], errors="coerce")
        anchor = parsed.max()
        if pd.notna(anchor):
            days = _PRESET_DAYS[date_preset]
            start = anchor - pd.Timedelta(days=days)
            out = out[parsed >= start]
            notes.append(f"{date_preset} up to {anchor.date()}")
    elif date_column and date_column in out.columns and date_preset == "MTD":
        parsed = pd.to_datetime(out[date_column], errors="coerce")
        anchor = parsed.max()
        if pd.notna(anchor):
            start = anchor.replace(day=1)
            out = out[parsed >= start]
            notes.append(f"month to date ({anchor.strftime('%Y-%m')})")

    if category_column and category_column in out.columns and category != "All":
        out = out[out[category_column] == category]
        notes.append(str(category))

    label = " · ".join(notes) if notes else "All rows (no filters)"
    return out.reset_index(drop=True), label


def new_history_entry(
    question: str,
    result: PipelineResult,
    *,
    rag: bool = False,
    k: int = 8,
    max_rows: int = 100,
) -> dict[str, Any]:
    """Build a compact, serializable history record for one question."""
    return {
        "at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "question": question,
        "status": result.status,
        "rag": bool(rag),
        "k": int(k),
        "max_rows": int(max_rows),
        "model": result.model,
        "sql": result.sql or "",
        "tables": ", ".join(result.tables_used),
        "sources": len(result.retrieval_sources),
        "rows": result.row_count,
        "truncated": bool(result.truncated),
        "duration_ms": result.duration_ms,
        "error_code": result.error_code or "",
        "error_message": result.error_message or "",
    }


def history_to_dataframe(entries: Sequence[Mapping[str, Any]]) -> pd.DataFrame:
    """Render history records as a table (newest first)."""
    if not entries:
        return pd.DataFrame(
            columns=["at", "question", "status", "rows", "duration_ms", "model"]
        )
    df = pd.DataFrame(list(entries))
    columns = [
        "at", "question", "status", "rag", "rows", "duration_ms", "model", "error_code"
    ]
    return df[[c for c in columns if c in df.columns]].iloc[::-1].reset_index(drop=True)


def source_details(
    labels: Sequence[str], kb: KnowledgeBase | None = None
) -> list[dict[str, Any]]:
    """Resolve retrieved source labels to their verified chunk text.

    Only the labels come from the pipeline (no second embedding/API call);
    the chunk text is read from the local knowledge base for full transparency.
    """
    kb = kb or KnowledgeBase.load()
    from app.rag.chunking import build_chunks  # local import avoids import cycle

    chunks = {c.id: c for c in build_chunks(kb)}
    details: list[dict[str, Any]] = []
    for index, label in enumerate(labels, start=1):
        chunk = chunks.get(label)
        details.append(
            {
                "rank": index,
                "label": label,
                "type": chunk.type if chunk else "unknown",
                "source_id": chunk.source_id if chunk else label,
                "text": chunk.text if chunk else "Source not found in local knowledge base.",
                "tables": ", ".join(chunk.tables) if chunk else "",
                "metrics": ", ".join(chunk.metrics) if chunk else "",
                "found": chunk is not None,
            }
        )
    return details
