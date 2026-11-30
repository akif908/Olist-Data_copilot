"""Automatic chart recommendation and validated Plotly-compatible specs (Phase 7).

Recommendations are rule-based and conservative: when the data is empty, ragged,
all-null, over-sized, or has no meaningful dimension/measure pair, no chart is
recommended and the caller falls back to the formatted table.

Specs are plain JSON-compatible dicts (``{"data": [...], "layout": {...}}``) so
the Phase 9 Streamlit UI can pass them straight to Plotly. No plotting library
is imported here; no external service is contacted.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Any, Sequence

from app.analysis.formatting import (
    NUMERIC_KINDS,
    TEMPORAL_KINDS,
    ColumnKind,
    format_value,
)
from app.analysis.tables import FormattedTable

MAX_CATEGORICAL_POINTS = 60
MAX_SERIES_POINTS = 1000
MAX_PIE_CATEGORIES = 8

_TIME_HINTS = ("month", "date", "day", "year", "week", "time", "trend", "over time")
_SHARE_HINTS = ("share", "breakdown", "composition", "distribution", "proportion")
_PIE_HINTS = ("share", "composition", "breakdown", "proportion")


class ChartType(str, Enum):
    BAR = "bar"
    LINE = "line"
    PIE = "pie"
    AREA = "area"
    SCATTER = "scatter"


@dataclass(frozen=True)
class ChartRecommendation:
    chart_type: ChartType
    x_column: str
    y_column: str
    title: str
    reason: str


@dataclass(frozen=True)
class ChartSpec:
    """Validated, Plotly-compatible figure plus its recommendation."""

    chart_type: ChartType
    recommendation: ChartRecommendation
    figure: dict[str, Any]
    row_count: int

    def to_json(self) -> str:
        import json

        return json.dumps(self.figure, ensure_ascii=False, sort_keys=True)


@dataclass(frozen=True)
class ChartResult:
    spec: ChartSpec | None
    reason: str | None = None  # why a table fallback was used

    @property
    def has_chart(self) -> bool:
        return self.spec is not None


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _axis_values(table: FormattedTable, index: int) -> list[Any]:
    """Raw axis values (formatted for readability, dates already ISO strings)."""
    return [row[index] for row in table.rows]


def recommend_chart(table: FormattedTable, question: str = "") -> ChartRecommendation | None:
    """Choose a chart type, or return None when the result is unsuitable."""
    if table.is_empty:
        return None
    if len(table.columns) < 2:
        return None
    if table.row_count > MAX_SERIES_POINTS:
        return None

    numeric = [i for i, kind in enumerate(table.kinds) if kind in NUMERIC_KINDS]
    temporal = [i for i, kind in enumerate(table.kinds) if kind in TEMPORAL_KINDS]
    categorical = [
        i for i, kind in enumerate(table.kinds)
        if kind in {ColumnKind.TEXT, ColumnKind.BOOLEAN, ColumnKind.OTHER}
    ]
    if not numeric:
        return None

    q = (question or "").lower()
    measure = numeric[0]
    # Prefer a temporal axis, then a categorical label, then a second numeric
    # column (scatter). A single-column result is a KPI, not a chart.
    if temporal:
        dimension = temporal[0]
        if any(h in q for h in _TIME_HINTS) or table.row_count >= 3:
            chart = ChartType.AREA if "trend" in q or "cumulative" in q else ChartType.LINE
            return ChartRecommendation(
                chart_type=chart,
                x_column=table.columns[dimension],
                y_column=table.columns[measure],
                title=f"{table.columns[measure]} over {table.columns[dimension]}",
                reason="time-ordered dimension with a numeric measure",
            )
    if categorical:
        dimension = categorical[0]
        distinct = len({row[dimension] for row in table.rows})
        if distinct > MAX_CATEGORICAL_POINTS:
            return None
        values = [_as_float(row[measure]) for row in table.raw_rows]
        is_pie = (
            2 <= distinct <= MAX_PIE_CATEGORIES
            and all(v is not None and v >= 0 for v in values)
            and sum(v for v in values if v is not None) > 0
            and (any(h in q for h in _SHARE_HINTS)
                 or any(h in table.columns[dimension].lower() for h in _PIE_HINTS))
        )
        if is_pie:
            return ChartRecommendation(
                chart_type=ChartType.PIE,
                x_column=table.columns[dimension],
                y_column=table.columns[measure],
                title=f"{table.columns[measure]} by {table.columns[dimension]}",
                reason="small non-negative breakdown suitable for a pie chart",
            )
        return ChartRecommendation(
            chart_type=ChartType.BAR,
            x_column=table.columns[dimension],
            y_column=table.columns[measure],
            title=f"{table.columns[measure]} by {table.columns[dimension]}",
            reason="categorical dimension with a numeric measure",
        )
    if len(numeric) >= 2:
        return ChartRecommendation(
            chart_type=ChartType.SCATTER,
            x_column=table.columns[numeric[0]],
            y_column=table.columns[numeric[1]],
            title=f"{table.columns[numeric[1]]} vs {table.columns[numeric[0]]}",
            reason="two numeric measures; relationship shown as scatter",
        )
    return None


def _trace(rec: ChartRecommendation, table: FormattedTable,
           x_index: int, y_index: int) -> dict[str, Any]:
    # Axis data must use RAW numeric values; formatted display strings contain
    # BRL symbols and Brazilian separators and are only for labels/tooltips.
    xs = _axis_values(table, x_index)
    ys = [_as_float(row[y_index]) for row in table.raw_rows]
    labels = [_as_float(row[x_index]) for row in table.raw_rows]
    y_formatted = [row[y_index] for row in table.rows]

    if rec.chart_type is ChartType.PIE:
        return {
            "type": "pie",
            "labels": xs,
            "values": ys,
            "text": y_formatted,
            "hovertemplate": "%{label}: %{text}<extra></extra>",
        }
    if rec.chart_type is ChartType.SCATTER:
        return {
            "type": "scatter",
            "mode": "markers",
            "x": labels if all(v is not None for v in labels) else xs,
            "y": ys,
            "text": y_formatted,
            "hovertemplate": "%{x}: %{text}<extra></extra>",
        }
    trace: dict[str, Any] = {
        "type": "scatter" if rec.chart_type in {ChartType.LINE, ChartType.AREA} else "bar",
        "x": xs,
        "y": ys,
        "text": y_formatted,
        "hovertemplate": "%{x}: %{text}<extra></extra>",
    }
    if rec.chart_type in {ChartType.LINE, ChartType.AREA}:
        trace["mode"] = "lines+markers"
    if rec.chart_type is ChartType.AREA:
        trace["fill"] = "tozeroy"
    return trace


def build_chart(
    table: FormattedTable, question: str = ""
) -> ChartResult:
    """Recommend, build and validate a chart; fall back to a table on failure."""
    rec = recommend_chart(table, question)
    if rec is None:
        return ChartResult(
            None, "no suitable chart for this result; showing formatted table"
        )
    try:
        x_index = table.columns.index(rec.x_column)
        y_index = table.columns.index(rec.y_column)
        trace = _trace(rec, table, x_index, y_index)
        figure = {
            "data": [trace],
            "layout": {
                "title": rec.title,
                "xaxis": {"title": rec.x_column},
                "yaxis": {"title": rec.y_column},
                "hovermode": "closest",
            },
        }
        _validate_figure(figure, rec, table)
    except (ValueError, TypeError, KeyError, OverflowError) as exc:
        return ChartResult(None, f"chart validation failed: {exc}; showing formatted table")
    return ChartResult(
        ChartSpec(
            chart_type=rec.chart_type,
            recommendation=rec,
            figure=figure,
            row_count=table.row_count,
        )
    )


def _validate_figure(
    figure: dict[str, Any], rec: ChartRecommendation, table: FormattedTable
) -> None:
    """Fail closed on malformed chart data — never emit an unusable spec."""
    traces = figure.get("data")
    if not isinstance(traces, list) or len(traces) != 1:
        raise ValueError("expected exactly one trace")
    trace = traces[0]
    if trace.get("type") not in {t.value for t in ChartType}:
        raise ValueError("unknown chart type in trace")

    if rec.chart_type is ChartType.PIE:
        labels, values = trace.get("labels"), trace.get("values")
        if not isinstance(labels, list) or not isinstance(values, list):
            raise ValueError("pie labels/values missing")
        if not labels or len(labels) != len(values):
            raise ValueError("pie label/value lengths differ")
        if any(v is None or v < 0 for v in values):
            raise ValueError("pie requires non-negative numeric values")
        if sum(values) <= 0:
            raise ValueError("pie requires a positive total")
        return

    xs, ys = trace.get("x"), trace.get("y")
    if not isinstance(xs, list) or not isinstance(ys, list):
        raise ValueError("axis data missing")
    if len(xs) != len(ys) or not xs:
        raise ValueError("axis lengths differ or are empty")
    if len(ys) > MAX_SERIES_POINTS:
        raise ValueError("too many chart points")
    if any(v is None for v in ys):
        raise ValueError("numeric axis contains null values")
    if rec.chart_type is ChartType.SCATTER:
        if any(v is None for v in xs):
            raise ValueError("scatter x-axis contains null values")

    layout = figure.get("layout")
    if not isinstance(layout, dict) or not layout.get("title"):
        raise ValueError("chart layout is missing a title")
