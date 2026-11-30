"""Column-kind inference and value formatting for verified query results (Phase 7).

Formatting is deterministic and locale-aware for the Olist dataset: currency is
BRL with Brazilian separators (``R$ 1.234,56``), percentages are appended as-is
because the glossary defines rate metrics already scaled to percent (0.63 means
0.63%), and dates are ISO 8601. Nothing here guesses missing values: NULL/None is
rendered as an explicit em dash.

No external dependency and no database access.
"""
from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Any, Iterable, Mapping, Sequence


class ColumnKind(str, Enum):
    """Semantic type of a result column, used for formatting and chart rules."""

    TEXT = "text"
    INTEGER = "integer"
    DECIMAL = "decimal"
    CURRENCY = "currency"
    PERCENT = "percent"
    DATE = "date"
    DATETIME = "datetime"
    BOOLEAN = "boolean"
    OTHER = "other"


NUMERIC_KINDS = frozenset(
    {ColumnKind.INTEGER, ColumnKind.DECIMAL, ColumnKind.CURRENCY, ColumnKind.PERCENT}
)
TEMPORAL_KINDS = frozenset({ColumnKind.DATE, ColumnKind.DATETIME})

_NULL_DISPLAY = "—"
_CURRENCY_HINTS = (
    "revenue", "value", "price", "payment", "freight", "amount", "cost", "salary",
)
_PERCENT_HINTS = ("pct", "percent", "rate", "share", "ratio")
_DATE_HINTS = ("date", "month", "day", "year", "week", "timestamp")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_MONTH = re.compile(r"^\d{4}-\d{2}$")
_ISO_DATETIME = re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}")


def _non_null(values: Iterable[Any]) -> list[Any]:
    return [v for v in values if v is not None]


def _looks_numeric(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float, Decimal)):
        return True
    if isinstance(value, str):
        try:
            Decimal(value.strip())
            return True
        except (InvalidOperation, ValueError):
            return False
    return False


def _looks_temporal(value: Any) -> bool:
    if isinstance(value, (dt.datetime, dt.date)):
        return True
    if isinstance(value, str):
        text = value.strip()
        return bool(
            _ISO_DATE.match(text) or _ISO_MONTH.match(text) or _ISO_DATETIME.match(text)
        )
    return False


def infer_column_kind(
    name: str,
    values: Sequence[Any],
    *,
    metric_units: Mapping[str, str] | None = None,
    metrics_used: Sequence[str] = (),
) -> ColumnKind:
    """Infer a column's semantic kind from its name and non-null values.

    ``metrics_used`` from the pipeline can disambiguate a single numeric column:
    a BRL metric makes it currency, a percent metric makes it percent. Explicit
    column-name hints take precedence over raw Python types.
    """
    lowered = (name or "").lower()
    sample = _non_null(values)

    # A single metric result frequently names the column generically ("n"), so
    # the glossary unit is the strongest signal when exactly one metric is used.
    if len(metrics_used) == 1 and len(sample) > 0 and all(_looks_numeric(v) for v in sample):
        unit = (metric_units or {}).get(metrics_used[0], "").lower()
        if unit == "brl" or "brl" in unit or "reais" in unit:
            return ColumnKind.CURRENCY
        if unit == "percent" or "%" in unit:
            return ColumnKind.PERCENT

    if any(h in lowered for h in _PERCENT_HINTS) and sample and all(
        _looks_numeric(v) for v in sample
    ):
        return ColumnKind.PERCENT
    if any(h in lowered for h in _CURRENCY_HINTS) and sample and all(
        _looks_numeric(v) for v in sample
    ):
        return ColumnKind.CURRENCY

    if sample and all(_looks_temporal(v) for v in sample):
        if any(isinstance(v, dt.datetime) for v in sample) or any(
            isinstance(v, str) and _ISO_DATETIME.match(v.strip()) for v in sample
        ):
            return ColumnKind.DATETIME
        return ColumnKind.DATE
    if any(h in lowered for h in _DATE_HINTS) and sample and all(
        _looks_temporal(v) for v in sample
    ):
        return ColumnKind.DATE

    if sample and all(isinstance(v, bool) for v in sample):
        return ColumnKind.BOOLEAN
    if sample and all(_looks_numeric(v) for v in sample):
        if all(
            isinstance(v, int) and not isinstance(v, bool)
            or isinstance(v, str) and "." not in v
            for v in sample
        ):
            return ColumnKind.INTEGER
        return ColumnKind.DECIMAL
    return ColumnKind.TEXT


def _as_decimal(value: Any) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        return Decimal(int(value))
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    return Decimal(str(value).strip())


def _br_number(number: Decimal, decimals: int = 2) -> str:
    """Brazilian grouping: 1.234,56 (no locale dependency)."""
    try:
        rounded = number.quantize(Decimal(1).scaleb(-decimals))
    except (InvalidOperation, ValueError):
        rounded = number
    integer_part, _, fractional_part = f"{rounded:f}".partition(".")
    sign = ""
    if integer_part.startswith("-"):
        sign, integer_part = "-", integer_part[1:]
    grouped = f"{int(integer_part):,}".replace(",", ".")
    if decimals == 0 or not fractional_part:
        return f"{sign}{grouped}"
    return f"{sign}{grouped},{fractional_part}"


def format_value(value: Any, kind: ColumnKind) -> str:
    """Format one cell. NULL is always explicit, never silently blank."""
    if value is None:
        return _NULL_DISPLAY

    if kind is ColumnKind.BOOLEAN:
        return "yes" if value else "no"

    if kind in TEMPORAL_KINDS:
        if isinstance(value, dt.datetime):
            return value.strftime("%Y-%m-%d %H:%M" if kind is ColumnKind.DATETIME else "%Y-%m-%d")
        if isinstance(value, dt.date):
            return value.strftime("%Y-%m-%d")
        text = str(value).strip()
        return text[:16].replace("T", " ") if kind is ColumnKind.DATETIME else text[:10]

    if kind in NUMERIC_KINDS:
        try:
            number = _as_decimal(value)
        except (InvalidOperation, ValueError, TypeError):
            return str(value)
        if kind is ColumnKind.CURRENCY:
            return f"R$ {_br_number(number, 2)}"
        if kind is ColumnKind.PERCENT:
            return f"{_br_number(number, 2)}%"
        if kind is ColumnKind.INTEGER:
            return _br_number(number, 0)
        # Preserve precision beyond two decimals without float artefacts.
        normalized = number.normalize()
        decimals = max(0, -normalized.as_tuple().exponent) if normalized == normalized else 2
        return _br_number(number, min(decimals, 6))

    return str(value)


def format_stat_value(value: Any, kind: ColumnKind) -> str:
    """Format a mean/median without rounding away its fractional part.

    Integer columns are valid inputs to averages; rendering those averages as
    integers would silently misstate the statistic.
    """
    if kind is ColumnKind.INTEGER:
        return format_value(value, ColumnKind.DECIMAL)
    return format_value(value, kind)


def metric_units(glossary: Mapping[str, Any] | None) -> dict[str, str]:
    """Map glossary metric ids to their declared units (BRL, percent, ...)."""
    if not glossary:
        return {}
    return {
        m["id"]: str(m.get("unit", ""))
        for m in glossary.get("metrics", [])
        if isinstance(m, dict) and "id" in m
    }
