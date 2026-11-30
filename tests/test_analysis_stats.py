"""Phase 7 Step 2 — KPI extraction, statistics and analytical summaries."""
from __future__ import annotations

from decimal import Decimal

from app.analysis.formatting import ColumnKind
from app.analysis.stats import compute_statistics, extract_kpis
from app.analysis.summary import generate_summary
from app.analysis.tables import build_table

METRIC_LABELS = {"average_order_value": "Average order value (AOV)"}
METRIC_UNITS = {"average_order_value": "BRL per order"}


def test_statistics_numeric_and_nulls():
    stats = compute_statistics(
        ("n",), ((1,), (2,), (None,)), (ColumnKind.INTEGER,)
    )
    s = stats[0]
    assert s.count == 2 and s.nulls == 1
    assert s.minimum == "1" and s.maximum == "2"
    assert s.mean == "1,5" and s.total == "3" and s.distinct == 2


def test_statistics_text_range():
    stats = compute_statistics(
        ("category",), (("b",), ("a",)), (ColumnKind.TEXT,)
    )
    assert stats[0].minimum == "a" and stats[0].maximum == "b"
    assert stats[0].mean is None


def test_scalar_kpi_uses_glossary_label_and_unit():
    kpis = extract_kpis(
        ("n",), ((Decimal("160.99"),),), (ColumnKind.CURRENCY,),
        metrics_used=("average_order_value",),
        metric_labels=METRIC_LABELS, metric_units=METRIC_UNITS,
    )
    assert len(kpis) == 1
    assert kpis[0].label == "Average order value (AOV)"
    assert kpis[0].value == "R$ 160,99"
    assert kpis[0].unit == "BRL per order"


def test_multi_row_kpis_total_not_ids():
    kpis = extract_kpis(
        ("order_id", "items"), ((1, 3), (2, 4)),
        (ColumnKind.INTEGER, ColumnKind.INTEGER),
    )
    assert len(kpis) == 1
    assert kpis[0].label == "Total Items"
    assert kpis[0].value == "7"


def test_empty_results_no_kpis():
    assert extract_kpis(("n",), (), (ColumnKind.INTEGER,)) == ()


def test_summary_is_grounded_and_mentions_truncation():
    table = build_table(("n",), ((1,), (2,)), truncated=True, max_rows=2)
    stats = compute_statistics(("n",), ((1,), (2,)), (ColumnKind.INTEGER,))
    kpis = extract_kpis(("n",), ((1,), (2,)), (ColumnKind.INTEGER,))
    text = generate_summary(table, stats, kpis, explanation="counts rows")
    assert "counts rows" in text
    assert "range 1 to 2" in text
    assert "truncated" in text
    assert "999" not in text  # no invented figures


def test_summary_empty_result():
    table = build_table(("n",), ())
    text = generate_summary(table, (), ())
    assert "no rows" in text
