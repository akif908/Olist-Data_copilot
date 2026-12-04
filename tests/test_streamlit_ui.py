"""Offline tests for the Streamlit presentation layer.

No live API calls: verified reference artifacts and synthetic pipeline results
are used. The backend pipeline itself is covered by its own test modules.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from app.agent.pipeline import PipelineResult
from app.ui import data, services
from app.ui.charts import to_plotly


@pytest.fixture(scope="module")
def baseline() -> data.BaselineDashboard:
    return data.load_baseline()


def test_baseline_uses_verified_artifacts(baseline: data.BaselineDashboard) -> None:
    labels = {kpi.label for kpi in baseline.kpis}
    assert {"Order count", "Customer count", "Average order value (AOV)"} <= labels
    aov = next(k for k in baseline.kpis if k.label.startswith("Average"))
    assert "160" in aov.value and aov.sql.startswith("SELECT")
    assert all(panel.chart.spec is not None for panel in baseline.charts)
    assert "health_beauty" in baseline.category_options


def test_baseline_charts_are_plotly_compatible(baseline: data.BaselineDashboard) -> None:
    types = []
    for panel in baseline.charts:
        fig = to_plotly(panel.chart.spec.figure)
        assert fig is not None
        assert len(fig.data) == 1
        types.append(fig.data[0].type)
    assert "scatter" in types and "bar" in types


def test_result_to_dataframe_and_display_filters() -> None:
    result = PipelineResult(
        question="monthly orders",
        status="ok",
        columns=("month", "category", "order_count"),
        rows=(("2018-09-01", "a", 16), ("2018-10-01", "b", 4)),
        row_count=2,
    )
    frame = data.result_to_dataframe(result)
    assert list(frame.columns) == ["month", "category", "order_count"]

    filtered, label = data.apply_filters(
        frame, date_column="month", date_preset="30d",
        category_column="category", category="b",
    )
    assert len(filtered) == 1
    assert filtered.iloc[0]["category"] == "b"
    assert "30d" in label

    unfiltered, label = data.apply_filters(frame, date_preset="All")
    assert len(unfiltered) == 2 and label.startswith("All rows")


def test_result_to_dataframe_empty_is_safe() -> None:
    assert data.result_to_dataframe(None).empty
    assert data.result_to_dataframe(PipelineResult(question="x", status="error")).empty


def test_history_record_is_compact_and_renderable() -> None:
    result = PipelineResult(question="How many orders?", status="ok",
                            sql="SELECT 1", row_count=1, duration_ms=3.5)
    entry = data.new_history_entry("How many orders?", result, rag=True)
    assert entry["status"] == "ok" and entry["rag"] is True
    assert isinstance(entry["at"], str) and entry["rows"] == 1
    frame = data.history_to_dataframe([entry])
    assert frame.iloc[0]["question"] == "How many orders?"


def test_source_details_resolve_local_knowledge_chunks() -> None:
    details = data.source_details(
        ["metric:order_count", "example:ex_order_count", "missing:chunk"]
    )
    assert [d["rank"] for d in details] == [1, 2, 3]
    assert details[0]["type"] == "metric" and details[0]["found"]
    assert "SELECT count(*)" in details[0]["text"]
    assert details[2]["found"] is False


def test_services_convert_setup_errors_into_sanitized_results(monkeypatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "unsupported_provider")
    response = services.ask("How many orders?")
    assert response.result.status == "error"
    assert response.result.error_code == "llm_unavailable"
    assert "unsupported_provider" not in (response.result.error_message or "")
    assert response.analysis is None


def test_backend_status_never_exposes_secrets() -> None:
    status = services.backend_status()
    blob = str(status)
    assert "gsk_" not in blob and "sk-or" not in blob and "AQ." not in blob
    assert status["Query role"] == "copilot_ro"


def test_streamlit_app_renders_offline(monkeypatch) -> None:
    st = pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    app = AppTest.from_file(
        Path(__file__).resolve().parents[1] / "streamlit_app.py", default_timeout=60
    )
    app.run()
    assert not app.exception
    assert len(app.get("plotly_chart")) >= 2
    assert len(app.button) >= 10

    # Results view with an injected verified result (no API calls).
    app.session_state["view"] = "results"
    app.session_state["active_result"] = PipelineResult(
        question="How many orders?", status="ok", sql="SELECT 99",
        columns=("order_count",), rows=((99441,),), row_count=1,
    )
    app.run()
    assert not app.exception
    assert any("SELECT 99" in element.value for element in app.code)
