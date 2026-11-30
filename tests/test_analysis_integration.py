"""Phase 7 Step 4 — orchestration and CLI wiring tests (offline)."""
from __future__ import annotations

import json

from app.agent.pipeline import PipelineResult
from app.analysis.analysis import AnalysisResult, analyze_result
from app.analysis.charts import ChartType


def _ok(columns, rows, metrics_used=(), explanation=""):
    return PipelineResult(
        question="Which categories by revenue?", status="ok",
        explanation=explanation, metrics_used=metrics_used,
        columns=columns, rows=rows, row_count=len(rows),
    )


def test_analyze_ok_result_full_pipeline():
    a = analyze_result(
        _ok(("category", "revenue"),
            (("health_beauty", 1258681.34), ("watches_gifts", 1205005.68)))
    )
    assert isinstance(a, AnalysisResult)
    assert a.table.rows[0][1] == "R$ 1.258.681,34"
    assert a.kpis[0].value == "R$ 2.463.687,02"
    assert "range" in a.summary
    assert a.has_chart and a.chart.spec.chart_type in {ChartType.BAR, ChartType.PIE}


def test_analyze_empty_result_falls_back_to_table():
    a = analyze_result(_ok(("n",), ()))
    assert a is not None and a.table.is_empty
    assert not a.has_chart
    assert "no rows" in a.summary
    rendered = a.render()
    assert "No rows were returned" in rendered
    assert "formatted table above" in rendered


def test_analyze_non_ok_returns_none():
    for status in ("unsupported", "rejected", "error"):
        r = PipelineResult(question="q", status=status)
        assert analyze_result(r) is None


def test_analyze_scalar_aov_uses_glossary_unit():
    a = analyze_result(
        _ok(("n",), ((160.99,),), metrics_used=("average_order_value",),
            explanation="AOV definition")
    )
    assert a.kpis[0].label == "Average order value (AOV)"
    assert a.kpis[0].value == "R$ 160,99"
    assert not a.has_chart  # a single-row scalar is a KPI, not a chart


def test_chart_spec_is_json_serializable_and_render_contains_spec():
    a = analyze_result(
        _ok(("month", "order_count"),
            (("2017-01-01", 800), ("2017-02-01", 1780), ("2017-03-01", 2682)))
    )
    assert a.has_chart
    json.loads(a.chart.spec.to_json())
    assert "Recommended chart: line" in a.render()


def test_cli_analysis_flag_adds_structured_output(monkeypatch, capsys):
    import scripts.ask as ask_mod
    from app.agent import pipeline as pipeline_mod
    from app.database.executor import ExecutionResult
    from app.llm.base import LLMResult, LLMService

    class FakeLLM(LLMService):
        provider = "fake"

        def generate(self, prompt, *, system=None, temperature=0.0, max_tokens=2048):
            return LLMResult(
                text=json.dumps({
                    "answerable": True, "sql": "SELECT count(*) AS n FROM orders",
                    "explanation": "counts rows", "tables_used": ["orders"],
                    "metrics_used": ["order_count"], "unsupported_reason": None,
                }),
                model="fake-model", prompt_tokens=1, completion_tokens=1,
            )

    def executor(sql, **kwargs):
        return ExecutionResult(
            sql=sql, columns=("n",), rows=((99441,),), row_count=1,
            truncated=False, max_rows=1000, duration_ms=1.0,
        )

    monkeypatch.setattr(ask_mod, "create_llm_service", lambda: FakeLLM())
    monkeypatch.setattr(pipeline_mod, "execute_sql", executor)
    monkeypatch.setattr(
        "sys.argv", ["ask", "How many orders?", "--analysis", "--table-style", "markdown"]
    )
    ask_mod.main()
    out = capsys.readouterr().out
    assert "=== FORMATTED RESULT ===" in out
    assert "=== ANALYTICAL SUMMARY ===" in out
    assert "99.441" in out
    assert "| n" in out  # markdown table
    assert "Chart unavailable" in out  # scalar result falls back to table
