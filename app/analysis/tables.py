"""Structured, formatted data tables with explicit empty-result handling (Phase 7).

A ``FormattedTable`` is the single representation shared by summaries and chart
validation. Rendering to plain text or Markdown is a pure function of that data;
no SQL, no network, no external dependency.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

from app.analysis.formatting import (
    ColumnKind,
    format_value,
    infer_column_kind,
    metric_units,
)

EMPTY_MESSAGE = "No rows were returned for this query."


class TableError(ValueError):
    """Result data is structurally invalid (ragged rows, no columns, ...)."""


@dataclass(frozen=True)
class FormattedTable:
    columns: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]                  # formatted display strings
    raw_rows: tuple[tuple[Any, ...], ...]              # original values for computation
    kinds: tuple[ColumnKind, ...]
    row_count: int
    truncated: bool = False
    max_rows: int | None = None

    @property
    def is_empty(self) -> bool:
        return self.row_count == 0

    def note(self) -> str:
        parts = [f"{self.row_count} row(s)"]
        if self.max_rows is not None:
            parts.append(f"max {self.max_rows}")
        if self.truncated:
            parts.append("TRUNCATED — more rows available")
        return "(" + ", ".join(parts) + ")"


def build_table(
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
    *,
    metrics_used: Sequence[str] = (),
    glossary: dict | None = None,
    truncated: bool = False,
    max_rows: int | None = None,
) -> FormattedTable:
    """Validate and format a raw result grid.

    Empty results are valid: they produce a table with zero rows rather than an
    exception. Ragged rows and missing column names are rejected, so a malformed
    result can never reach chart generation.
    """
    cols = tuple(str(c) for c in columns)
    if not cols:
        raise TableError("result has no columns")
    if len(set(cols)) != len(cols):
        raise TableError("result has duplicate column names")

    normalized: list[tuple[Any, ...]] = []
    for row in rows:
        if len(row) != len(cols):
            raise TableError(
                f"result row has {len(row)} values for {len(cols)} columns"
            )
        normalized.append(tuple(row))

    units = metric_units(glossary)
    kinds = tuple(
        infer_column_kind(
            name,
            [r[i] for r in normalized],
            metric_units=units,
            metrics_used=metrics_used,
        )
        for i, name in enumerate(cols)
    )
    formatted = tuple(
        tuple(format_value(value, kind) for value, kind in zip(row, kinds))
        for row in normalized
    )
    return FormattedTable(
        columns=cols,
        rows=formatted,
        raw_rows=tuple(normalized),
        kinds=kinds,
        row_count=len(formatted),
        truncated=bool(truncated),
        max_rows=max_rows,
    )


def render_table(table: FormattedTable, *, style: str = "text") -> str:
    """Render a formatted table as aligned text or a Markdown table."""
    if style not in {"text", "markdown"}:
        raise TableError(f"unknown table style: {style}")
    if table.is_empty:
        return f"{EMPTY_MESSAGE}\n{table.note()}"

    widths = [
        max(len(table.columns[i]), *(len(row[i]) for row in table.rows))
        for i in range(len(table.columns))
    ]

    if style == "markdown":
        header = "| " + " | ".join(
            c.ljust(widths[i]) for i, c in enumerate(table.columns)
        ) + " |"
        divider = "| " + " | ".join("-" * w for w in widths) + " |"
        body = [
            "| " + " | ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)) + " |"
            for row in table.rows
        ]
        lines = [header, divider, *body]
    else:
        header = " | ".join(c.ljust(widths[i]) for i, c in enumerate(table.columns))
        divider = "-+-".join("-" * w for w in widths)
        body = [
            " | ".join(cell.ljust(widths[i]) for i, cell in enumerate(row))
            for row in table.rows
        ]
        lines = [header, divider, *body]

    lines.append(table.note())
    return "\n".join(lines)
