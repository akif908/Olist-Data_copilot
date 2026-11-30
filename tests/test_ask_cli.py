"""Phase 5 Step 6b — offline tests for the scripts/ask.py CLI wiring.

Verifies that the CLI entry point delegates to the safe pipeline (never the
admin connection) and prints the sanitized formatted result. The LLM and the
executor are faked; the real pipeline logic, validator and allowlist run.
"""
from __future__ import annotations

import inspect
import json

import pytest

from app.agent import pipeline as pipeline_mod
from app.database.executor import ExecutionResult
from app.llm.base import LLMResult, LLMService


class FakeLLM(LLMService):
    provider = "fake"

    def __init__(self, payload):
        self.payload = payload

    def generate(self, prompt, *, system=None, temperature=0.0, max_tokens=2048):
        return LLMResult(
            text=json.dumps(self.payload), model="fake-model",
            prompt_tokens=10, completion_tokens=5,
        )


def _payload(sql="SELECT count(*) AS n FROM orders", answerable=True, reason=None):
    return {
        "answerable": answerable,
        "sql": sql if answerable else None,
        "explanation": "counts rows",
        "tables_used": ["orders"],
        "metrics_used": [],
        "unsupported_reason": reason,
    }


def _run_main(monkeypatch, capsys, payload, executor=None):
    import scripts.ask as ask_mod

    monkeypatch.setattr(ask_mod, "create_llm_service", lambda: FakeLLM(payload))
    if executor is not None:
        monkeypatch.setattr(pipeline_mod, "execute_sql", executor)
    monkeypatch.setattr(
        "sys.argv", ["ask", "How many orders are in the database?"]
    )
    ask_mod.main()
    return capsys.readouterr().out


def _ok_executor(calls):
    def executor(sql, **kwargs):
        calls.append((sql, kwargs))
        assert kwargs.get("validate") is True, "pipeline must execute validated"
        return ExecutionResult(
            sql=sql, columns=("n",), rows=((99441,),), row_count=1,
            truncated=False, max_rows=1000, duration_ms=1.0,
        )
    return executor


def test_cli_ok_path_prints_executed_rows(monkeypatch, capsys):
    calls: list = []
    out = _run_main(monkeypatch, capsys, _payload(), executor=_ok_executor(calls))
    assert len(calls) == 1, "exactly one execution through the safe executor"
    assert "Executed SQL (validated, read-only):" in out
    assert "99441" in out
    assert "NOT ANSWERABLE" not in out


def test_cli_unsupported_prints_reason_without_execution(monkeypatch, capsys):
    calls: list = []
    out = _run_main(
        monkeypatch, capsys,
        _payload(answerable=False, reason="net profit requires cost data that is absent"),
        executor=_ok_executor(calls),
    )
    assert calls == [], "unsupported questions must never reach the executor"
    assert "NOT ANSWERABLE from this database." in out
    assert "net profit" in out


def test_cli_error_status_is_sanitized_not_raised(monkeypatch, capsys):
    from app.database.executor import ExecutionError

    def failing_executor(sql, **kwargs):
        raise ExecutionError(
            'permission denied for table sellers (SQLSTATE 42501)', "permission_denied"
        )

    out = _run_main(monkeypatch, capsys, _payload(), executor=failing_executor)
    assert "Pipeline error [permission_denied]" in out
    assert "permission denied" in out  # sanitized message, fail-closed print


def test_cli_module_has_no_admin_connection_or_raw_generator():
    import scripts.ask as ask_mod

    src = inspect.getsource(ask_mod)
    assert "get_connection" not in src, "admin connection must not appear in the CLI"
    assert "run_pipeline" in src and "format_result" in src
    assert not hasattr(ask_mod, "get_connection")
    # The Phase 3 dev-only --execute flag is gone (no argparse registration).
    assert '"--execute"' not in src
    assert "openrouter.ai" not in src.lower()
    assert "list_models" in src


def test_list_models_uses_groq_endpoint(monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    import scripts.ask as ask_mod

    resp = type("Resp", (), {
        "status_code": 200,
        "json": lambda self: {"data": [{"id": "openai/gpt-oss-120b", "context_window": 131072}]},
    })()
    from unittest.mock import Mock
    get = Mock(return_value=resp)
    monkeypatch.setattr(ask_mod.httpx, "get", get)
    fake_settings = type("Settings", (), {
        "api_key": "secret-key", "base_url": "",
        "from_env": staticmethod(lambda: type("S", (), {
            "api_key": "secret-key", "base_url": ""})()),
    })
    monkeypatch.setattr(ask_mod, "LLMSettings", fake_settings)
    monkeypatch.setattr("sys.argv", ["ask", "--list-models"])
    ask_mod.main()
    out = capsys.readouterr().out
    assert "openai/gpt-oss-120b" in out
    assert "ctx 131072" in out
    assert get.call_args.args[0] == "https://api.groq.com/openai/v1/models"
    assert get.call_args.kwargs["headers"]["Authorization"] == "Bearer secret-key"
    assert get.call_args.kwargs["trust_env"] is False
