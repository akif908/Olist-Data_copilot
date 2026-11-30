"""Groq LLM service tests with mocked HTTP — no network, no API key.

Covers: factory registration, default provider, key handling, transport
success/error sanitization, 429 retry with retry-after, and reasoning_effort
gating to the documented gpt-oss reasoning models.
"""
from __future__ import annotations

import json
from unittest.mock import Mock

import pytest

from app.config import LLMSettings
from app.llm.base import LLMError
from app.llm.groq import DEFAULT_MODEL, GroqService
from app.llm.provider_factory import create_llm_service


def _response(status: int, body: dict, headers: dict | None = None) -> Mock:
    resp = Mock()
    resp.status_code = status
    resp.json.return_value = body
    resp.text = json.dumps(body)
    resp.headers = headers or {}
    return resp


def _ok_body(content: str = "hello") -> dict:
    return {
        "choices": [{"message": {"content": content}}],
        "model": DEFAULT_MODEL,
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }


# --- Config & factory --------------------------------------------------------

def test_factory_creates_groq_with_default_model() -> None:
    svc = create_llm_service(LLMSettings("groq", "k", "", ""))
    assert isinstance(svc, GroqService)
    assert svc.model == DEFAULT_MODEL == "openai/gpt-oss-120b"


def test_factory_groq_respects_configured_model() -> None:
    svc = create_llm_service(LLMSettings("groq", "k", "openai/gpt-oss-20b", ""))
    assert svc.model == "openai/gpt-oss-20b"


def test_default_llm_provider_is_groq(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    assert LLMSettings.from_env().provider == "groq"


def test_groq_requires_key() -> None:
    with pytest.raises(LLMError, match="GROQ_API_KEY"):
        GroqService(api_key="")


def test_factory_rejects_unknown_provider() -> None:
    with pytest.raises(LLMError, match="Unsupported LLM_PROVIDER"):
        create_llm_service(LLMSettings("nosuchprovider", "k", "m", ""))


# --- Transport (mocked HTTP) ---------------------------------------------------

def test_transport_success(monkeypatch: pytest.MonkeyPatch) -> None:
    post = Mock(return_value=_response(200, _ok_body()))
    monkeypatch.setattr("app.llm.groq.httpx.post", post)
    svc = GroqService(api_key="secret-key")
    result = svc.generate("hi", system="be nice")
    assert result.text == "hello"
    assert result.model == DEFAULT_MODEL
    assert result.prompt_tokens == 10
    assert result.completion_tokens == 5
    _, kwargs = post.call_args
    # key travels in the header, never in the payload or URL
    assert kwargs["headers"]["Authorization"] == "Bearer secret-key"
    assert "secret-key" not in json.dumps(kwargs["json"])
    assert "secret-key" not in post.call_args.args[0]
    assert kwargs["json"]["messages"][0] == {"role": "system", "content": "be nice"}
    assert kwargs["json"]["messages"][1] == {"role": "user", "content": "hi"}
    assert kwargs["trust_env"] is False
    assert post.call_args.args[0] == "https://api.groq.com/openai/v1/chat/completions"


def test_reasoning_effort_sent_for_gpt_oss(monkeypatch: pytest.MonkeyPatch) -> None:
    post = Mock(return_value=_response(200, _ok_body()))
    monkeypatch.setattr("app.llm.groq.httpx.post", post)
    GroqService(api_key="k").generate("hi")
    assert post.call_args.kwargs["json"]["reasoning_effort"] == "low"


def test_reasoning_effort_omitted_for_other_models(monkeypatch: pytest.MonkeyPatch) -> None:
    post = Mock(return_value=_response(200, _ok_body()))
    monkeypatch.setattr("app.llm.groq.httpx.post", post)
    GroqService(api_key="k", model="qwen/qwen3.8-27b").generate("hi")
    assert "reasoning_effort" not in post.call_args.kwargs["json"]


def test_transport_error_sanitized(monkeypatch: pytest.MonkeyPatch) -> None:
    post = Mock(return_value=_response(401, {"error": {"message": "Invalid key"}}))
    monkeypatch.setattr("app.llm.groq.httpx.post", post)
    svc = GroqService(api_key="secret-key")
    with pytest.raises(LLMError) as excinfo:
        svc.generate("hi")
    assert "401" in str(excinfo.value)
    assert "secret-key" not in str(excinfo.value)
    assert post.call_count == 1  # 401 is not retryable


def test_transport_retries_on_429(monkeypatch: pytest.MonkeyPatch) -> None:
    post = Mock(side_effect=[
        _response(429, {"error": {"message": "slow down"}}),
        _response(200, _ok_body("ok")),
    ])
    monkeypatch.setattr("app.llm.groq.httpx.post", post)
    monkeypatch.setattr("app.llm.groq.time.sleep", lambda s: None)
    result = GroqService(api_key="k").generate("hi")
    assert result.text == "ok"
    assert post.call_count == 2


def test_retry_honours_retry_after(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    post = Mock(side_effect=[
        _response(429, {"error": {"message": "rate limited"}}, {"retry-after": "7"}),
        _response(200, _ok_body("ok")),
    ])
    monkeypatch.setattr("app.llm.groq.httpx.post", post)
    monkeypatch.setattr("app.llm.groq.time.sleep", sleeps.append)
    GroqService(api_key="k").generate("hi")
    assert sleeps == [7.0]  # retry-after honoured, not the default backoff


def test_retry_after_capped(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    post = Mock(side_effect=[
        _response(429, {"error": {"message": "rate limited"}}, {"retry-after": "9999"}),
        _response(200, _ok_body("ok")),
    ])
    monkeypatch.setattr("app.llm.groq.httpx.post", post)
    monkeypatch.setattr("app.llm.groq.time.sleep", sleeps.append)
    GroqService(api_key="k").generate("hi")
    assert sleeps == [60.0]


def test_retries_exhausted_raises_sanitized(monkeypatch: pytest.MonkeyPatch) -> None:
    post = Mock(return_value=_response(429, {"error": {"message": "quota"}}))
    monkeypatch.setattr("app.llm.groq.httpx.post", post)
    monkeypatch.setattr("app.llm.groq.time.sleep", lambda s: None)
    with pytest.raises(LLMError, match="429"):
        GroqService(api_key="secret-key", max_retries=3).generate("hi")
    assert post.call_count == 3


def test_transport_failure_sanitized(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    post = Mock(side_effect=httpx.ConnectError("boom"))
    monkeypatch.setattr("app.llm.groq.httpx.post", post)
    monkeypatch.setattr("app.llm.groq.time.sleep", lambda s: None)
    with pytest.raises(LLMError) as excinfo:
        GroqService(api_key="secret-key", max_retries=2).generate("hi")
    assert "ConnectError" in str(excinfo.value)
    assert "secret-key" not in str(excinfo.value)
    assert post.call_count == 2


def test_unexpected_response_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    post = Mock(return_value=_response(200, {"no_choices": True}))
    monkeypatch.setattr("app.llm.groq.httpx.post", post)
    with pytest.raises(LLMError, match="unexpected response shape"):
        GroqService(api_key="k").generate("hi")