"""Summary statistics and KPI extraction from verified results (Phase 7).

All figures are computed from the actual result rows — no synthetic values and
no inference beyond the data. KPI labels/units come from the verified glossary
when the pipeline reports which metrics were used.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping, Sequence

from app.analysis.formatting import (
    NUMERIC_KINDS,
    ColumnKind,
    format_stat_value,
    format_value,
)


def _as_decimal(value: Any) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        return Decimal(int(value))
    return Decimal(str(value))


def _numeric_values(values: Sequence[Any]) -> list[Decimal]:
    out: list[Decimal] = []
    for value in values:
        if value is None:
            continue
        try:
            out.append(_as_decimal(value))
        except (InvalidOperation, ValueError, TypeError):
            continue
    return out


@dataclass(frozen=True)
class ColumnStats:
    column: str
    kind: ColumnKind
    count: int
    nulls: int
    distinct: int
    minimum: str | None
    maximum: str | None
    mean: str | None
    total: str | None
    median: str | None


def compute_statistics(
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
    kinds: Sequence[ColumnKind],
) -> tuple[ColumnStats, ...]:
    """Compute per-column statistics from raw (unformatted) values."""
    stats: list[ColumnStats] = []
    for i, name in enumerate(columns):
        column = [row[i] for row in rows]
        non_null = [v for v in column if v is not None]
        kind = kinds[i]
        numeric = _numeric_values(column) if kind in NUMERIC_KINDS else []

        if numeric:
            minimum = format_value(min(numeric), kind)
            maximum = format_value(max(numeric), kind)
            mean = format_stat_value(statistics.fmean(numeric), kind)
            total = format_value(sum(numeric), kind)
            median = format_stat_value(statistics.median(numeric), kind)
        elif non_null:
            comparable = [str(v) for v in non_null]
            minimum, maximum = min(comparable), max(comparable)
            mean = total = median = None
        else:
            minimum = maximum = mean = total = median = None

        stats.append(
            ColumnStats(
                column=name,
                kind=kind,
                count=len(non_null),
                nulls=len(column) - len(non_null),
                distinct=len({str(v) for v in non_null}),
                minimum=minimum,
                maximum=maximum,
                mean=mean,
                total=total,
                median=median,
            )
        )
    return tuple(stats)


def _humanize(name: str) -> str:
    return name.replace("_", " ").strip().capitalize() or "Value"


@dataclass(frozen=True)
class KPI:
    label: str
    value: str
    raw_value: Any
    kind: ColumnKind
    unit: str
    source_column: str


def extract_kpis(
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
    kinds: Sequence[ColumnKind],
    *,
    metrics_used: Sequence[str] = (),
    metric_labels: Mapping[str, str] | None = None,
    metric_units: Mapping[str, str] | None = None,
) -> tuple[KPI, ...]:
    """Extract KPIs from result values.

    Single-row scalar results become one KPI per numeric column, labelled from
    the glossary when a single metric is known. Multi-row results yield a
    ``Total`` KPI per numeric measure column (identifier columns are excluded).
    Empty results produce no KPIs.
    """
    if not rows:
        return ()
    labels = metric_labels or {}
    units = metric_units or {}

    def make_kpi(name: str, value: Any, kind: ColumnKind, label: str | None = None,
                 unit: str = "") -> KPI:
        return KPI(
            label=label or _humanize(name),
            value=format_value(value, kind),
            raw_value=value,
            kind=kind,
            unit=unit,
            source_column=name,
        )

    kpis: list[KPI] = []
    numeric_cols = [i for i, kind in enumerate(kinds) if kind in NUMERIC_KINDS]

    if len(rows) == 1:
        for i in numeric_cols:
            value = rows[0][i]
            if value is None:
                continue
            name, kind = columns[i], kinds[i]
            unit = units.get(metrics_used[0], "") if len(metrics_used) == 1 else ""
            label = labels.get(metrics_used[0]) if len(metrics_used) == 1 else None
            kpis.append(
                make_kpi(name, value, kind, label=label, unit=unit)
            )
        return tuple(kpis)

    for i in numeric_cols:
        name, kind = columns[i], kinds[i]
        if name.lower().endswith("_id") or name.lower() == "id":
            continue
        values = _numeric_values([row[i] for row in rows])
        if not values:
            continue
        kpis.append(
            make_kpi(name, sum(values), kind, label=f"Total {_humanize(name)}")
        )
    return tuple(kpis)
