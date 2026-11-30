"""Phase 7 Step 1 — offline tests for value formatting and structured tables."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from app.analysis.formatting import ColumnKind, format_value, infer_column_kind, metric_units
from app.analysis.tables import EMPTY_MESSAGE, TableError, build_table, render_table

GLOSSARY = {
    "metrics": [
        {"id": "average_order_value", "unit": "BRL per order"},
        {"id": "cancellation_rate", "unit": "percent"},
        {"id": "order_count", "unit": "orders"},
    ]
}


def test_format_value_null_is_explicit():
    assert format_value(None, ColumnKind.INTEGER) == "—"


def test_format_value_currency_brazilian():
    assert format_value(Decimal("160.99"), ColumnKind.CURRENCY) == "R$ 160,99"
    assert format_value(13591643.70, ColumnKind.CURRENCY) == "R$ 13.591.643,70"
    assert format_value(-1234.5, ColumnKind.CURRENCY) == "R$ -1.234,50"


def test_format_value_percent_already_scaled():
    # Glossary defines cancellation rate as 100 * canceled / all: 0.63 == 0.63%.
    assert format_value(0.63, ColumnKind.PERCENT) == "0,63%"


def test_format_value_dates_and_integers():
    assert format_value(dt.date(2018, 9, 1), ColumnKind.DATE) == "2018-09-01"
    assert format_value(dt.datetime(2018, 9, 1, 13, 45), ColumnKind.DATETIME) == (
        "2018-09-01 13:45"
    )
    assert format_value("2017-01-01T00:00:00", ColumnKind.DATETIME) == "2017-01-01 00:00"
    assert format_value(99441, ColumnKind.INTEGER) == "99.441"


def test_infer_kind_from_metric_unit_and_column_name():
    assert infer_column_kind(
        "n", [Decimal("160.99")], metric_units=metric_units(GLOSSARY),
        metrics_used=("average_order_value",),
    ) is ColumnKind.CURRENCY
    assert infer_column_kind(
        "n", [0.63], metric_units=metric_units(GLOSSARY),
        metrics_used=("cancellation_rate",),
    ) is ColumnKind.PERCENT
    assert infer_column_kind("cancellation_rate_pct", [0.63]) is ColumnKind.PERCENT
    assert infer_column_kind("month", ["2017-01-01"]) is ColumnKind.DATE
    assert infer_column_kind("n", [1, 2, 3]) is ColumnKind.INTEGER
    assert infer_column_kind("category", ["a", "b"]) is ColumnKind.TEXT


def test_build_table_formats_and_infers():
    table = build_table(
        ("month", "gross_item_value"),
        (("2017-01-01", Decimal("1258681.34")), ("2017-02-01", Decimal("1205005.68"))),
        glossary=GLOSSARY,
    )
    assert table.kinds == (ColumnKind.DATE, ColumnKind.CURRENCY)
    assert table.rows[0] == ("2017-01-01", "R$ 1.258.681,34")
    text = render_table(table)
    assert "gross_item_value" in text and "R$ 1.258.681,34" in text
    assert "2 row(s)" in text


def test_build_table_empty_result_is_valid():
    table = build_table(("n",), (), truncated=False, max_rows=20)
    assert table.is_empty and table.row_count == 0
    rendered = render_table(table)
    assert EMPTY_MESSAGE in rendered and "0 row(s)" in rendered


def test_build_table_markdown_render():
    table = build_table(("category", "n"), (("a", 1), ("b", 2)))
    rendered = render_table(table, style="markdown")
    assert rendered.startswith("| category")
    assert "---" in rendered


def test_build_table_rejects_ragged_rows_and_missing_columns():
    with pytest.raises(TableError):
        build_table(("a", "b"), ((1,),))
    with pytest.raises(TableError):
        build_table((), ())
    with pytest.raises(TableError):
        build_table(("a", "a"), ())


def test_render_table_rejects_unknown_style():
    with pytest.raises(TableError):
        render_table(build_table(("a",), ((1,),)), style="html")
