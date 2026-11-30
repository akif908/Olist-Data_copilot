"""Groq LLM service (OpenAI-compatible chat completions API).

Uses plain HTTP (httpx) — no provider SDK lock-in. Structured output is
prompt-based (same contract as the other LLM services); callers parse JSON
defensively.

Groq's free plan is tightly rate-limited (e.g. 8K tokens/minute for
openai/gpt-oss models), so transient 429/5xx/transport failures are retried
with exponential backoff honouring the ``retry-after`` header. Retrying never
switches the model or provider.

``reasoning_effort`` is sent only for the documented reasoning-capable
``openai/gpt-oss*`` models; other models receive no such parameter.

Credentials are read from configuration and never logged or included in
error messages.
"""
from __future__ import annotations

import time

import httpx

from app.llm.base import LLMError, LLMResult, LLMService

DEFAULT_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_MODEL = "openai/gpt-oss-120b"


class GroqService(LLMService):
    provider = "groq"

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_MODEL,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 90.0,
        max_retries: int = 4,
        reasoning_effort: str | None = "low",
    ) -> None:
        if not api_key:
            raise LLMError(
                "GROQ_API_KEY is not set. Add it to .env (see .env.example)."
            )
        if max_retries < 1:
            raise LLMError("max_retries must be >= 1")
        self._api_key = api_key
        self.model = model
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._max_retries = max_retries
        self._reasoning_effort = reasoning_effort

    def generate(
        self,
        prompt: str,
        *,
        system: str | None = None,
        temperature: float = 0.0,
        max_tokens: int = 2048,
    ) -> LLMResult:
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        payload: dict = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        # reasoning_effort is only valid on the gpt-oss reasoning models.
        if self._reasoning_effort and self.model.startswith("openai/gpt-oss"):
            payload["reasoning_effort"] = self._reasoning_effort
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

        resp = self._post_with_retry(payload, headers)
        if resp.status_code != 200:
            raise LLMError(self._sanitize_error(resp))

        try:
            data = resp.json()
            text = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError("Groq returned an unexpected response shape") from exc

        usage = data.get("usage") or {}
        return LLMResult(
            text=text or "",
            model=data.get("model", self.model),
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
        )

    def _post_with_retry(self, payload: dict, headers: dict) -> httpx.Response:
        """POST with backoff on transient failures. Never switches model."""
        last_resp: httpx.Response | None = None
        for attempt in range(self._max_retries):
            try:
                resp = httpx.post(
                    f"{self._base_url}/chat/completions",
                    json=payload,
                    headers=headers,
                    timeout=self._timeout,
                    # Ignore environment proxy settings: some Windows setups
                    # have NO_PROXY entries (e.g. bare ::1) that crash httpx's
                    # URL parser. The app connects directly (same as elsewhere).
                    trust_env=False,
                )
            except httpx.HTTPError as exc:
                if attempt == self._max_retries - 1:
                    raise LLMError(
                        f"Groq request failed: {type(exc).__name__}"
                    ) from exc
                time.sleep(self._backoff(attempt))
                continue

            last_resp = resp
            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt == self._max_retries - 1:
                    break
                time.sleep(self._retry_delay(resp, attempt))
                continue
            # 2xx or a non-retryable 4xx (e.g. 400/401/404): return as-is.
            return resp
        assert last_resp is not None
        return last_resp

    @staticmethod
    def _backoff(attempt: int) -> float:
        return min(2.0 * (2 ** attempt), 30.0)

    def _retry_delay(self, resp: httpx.Response, attempt: int) -> float:
        retry_after = resp.headers.get("retry-after")
        if retry_after:
            try:
                return min(max(float(retry_after), self._backoff(attempt)), 60.0)
            except ValueError:
                pass
        return self._backoff(attempt)

    @staticmethod
    def _sanitize_error(resp: httpx.Response) -> str:
        """Status + provider error message only. Never includes the API key."""
        detail = ""
        try:
            detail = resp.json().get("error", {}).get("message", "")
        except ValueError:
            pass
        detail = (detail or resp.text or "")[:300]
        return f"Groq API error {resp.status_code}: {detail}"