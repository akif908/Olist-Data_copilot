"""Phase 7 Step 3 — chart recommendation, specs, validation and fallback."""
from __future__ import annotations

import json
from decimal import Decimal

import pytest

from app.analysis.charts import (
    ChartResult,
    ChartType,
    build_chart,
    recommend_chart,
)
from app.analysis.tables import build_table


def test_line_chart_for_monthly_time_series():
    table = build_table(
        ("month", "order_count"),
        (("2017-01-01", 800), ("2017-02-01", 1780), ("2017-03-01", 2682)),
    )
    rec = recommend_chart(table, "Show order counts month by month")
    assert rec is not None and rec.chart_type is ChartType.LINE
    result = build_chart(table, "Show order counts month by month")
    assert result.has_chart
    trace = result.spec.figure["data"][0]
    assert trace["type"] == "scatter" and "lines" in trace["mode"]
    assert trace["x"] == ["2017-01-01", "2017-02-01", "2017-03-01"]
    assert trace["y"] == [800, 1780, 2682]
    json.loads(result.spec.to_json())  # must be JSON-serializable


def test_area_chart_for_trend_question():
    table = build_table(
        ("month", "revenue"), (("2017-01", 10), ("2017-02", 20), ("2017-03", 30))
    )
    rec = recommend_chart(table, "Show the revenue trend over time")
    assert rec is not None and rec.chart_type is ChartType.AREA
    assert build_chart(table, "Show the revenue trend over time").spec.figure["data"][0]["fill"] == (
        "tozeroy"
    )


def test_pie_chart_for_category_share():
    table = build_table(
        ("category", "revenue"),
        (("a", 50), ("b", 30), ("c", 20), ("d", 10)),
    )
    rec = recommend_chart(table, "What is the revenue share by product category?")
    assert rec is not None and rec.chart_type is ChartType.PIE
    trace = build_chart(table, "What is the revenue share by product category?").spec.figure["data"][0]
    assert trace["type"] == "pie"
    assert trace["values"] == [50, 30, 20, 10]


def test_bar_chart_for_many_categories_not_pie():
    rows = tuple((f"cat{i}", i + 1) for i in range(12))
    table = build_table(("category", "n"), rows)
    rec = recommend_chart(table, "Which categories have the most items?")
    assert rec is not None and rec.chart_type is ChartType.BAR


def test_scatter_chart_for_two_measures():
    table = build_table(
        ("items", "revenue"), ((1, 10.5), (2, 20.0), (3, 31.2))
    )
    rec = recommend_chart(table, "Compare items and revenue")
    assert rec is not None and rec.chart_type is ChartType.SCATTER
    trace = build_chart(table, "Compare items and revenue").spec.figure["data"][0]
    assert trace["mode"] == "markers"


def test_currency_chart_uses_raw_numeric_values():
    table = build_table(
        ("category", "gross_item_value"),
        (("health_beauty", Decimal("1258681.34")), ("watches_gifts", Decimal("1205005.68"))),
    )
    trace = build_chart(table, "Top categories by revenue").spec.figure["data"][0]
    assert trace["y"] == [1258681.34, 1205005.68]
    assert trace["text"] == ["R$ 1.258.681,34", "R$ 1.205.005,68"]


def test_single_column_and_empty_results_fall_back():
    single = build_table(("n",), ((99441,),))
    assert recommend_chart(single) is None
    empty = build_table(("n",), ())
    empty_result = build_chart(empty, "How many orders?")
    assert isinstance(empty_result, ChartResult)
    assert not empty_result.has_chart
    assert "table" in empty_result.reason


def test_unsuitable_data_falls_back_to_table():
    # Two categories but all-null measure: no chart may be emitted.
    table = build_table(("category", "n"), (("a", None), ("b", None)))
    result = build_chart(table, "Share by category")
    assert not result.has_chart
    assert "table" in result.reason


def test_oversized_categorical_result_falls_back():
    rows = tuple((f"cat{i}", i + 1) for i in range(70))
    result = build_chart(build_table(("category", "n"), rows), "Counts by category")
    assert not result.has_chart


def test_pie_rejects_negative_values_and_uses_bar_instead():
    result = build_chart(
        build_table(("category", "n"), (("a", -5), ("b", 10), ("c", 3))),
        "Share by category",
    )
    # A pie cannot represent negative values, but a bar chart can: the
    # recommendation degrades to bar rather than emitting an invalid pie.
    assert result.has_chart and result.spec.chart_type is ChartType.BAR


def test_chart_spec_chart_types_are_supported():
    assert {t.value for t in ChartType} == {"bar", "line", "pie", "area", "scatter"}
