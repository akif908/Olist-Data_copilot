"""Google Gemini embedding service via the generative-language REST API.

Plain HTTP (httpx) — no provider SDK lock-in. The configured model is used
verbatim; there is never a local or provider fallback.

For ``gemini-embedding-001`` documents and queries use the documented retrieval
task types (``RETRIEVAL_DOCUMENT`` / ``RETRIEVAL_QUERY``). Google requires manual
L2 normalization when requesting fewer than the default 3072 dimensions, so all
returned vectors are normalized here before ChromaDB stores them.

``gemini-embedding-2`` does not accept ``taskType``; for that model the documented
text task prefixes are used instead. Its embedding space is incompatible with
``gemini-embedding-001`` (the collection model metadata guard prevents mixing).

Credentials are read from configuration and never logged or included in error
messages.
"""
from __future__ import annotations

import math
import time

import httpx

from app.rag.embeddings import EmbeddingError, EmbeddingService

DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_MODEL = "gemini-embedding-001"
DEFAULT_OUTPUT_DIMENSIONALITY = 768
DEFAULT_BATCH_SIZE = 32


class GeminiEmbeddingService(EmbeddingService):
    provider = "gemini"

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_MODEL,
        base_url: str = DEFAULT_BASE_URL,
        output_dimensionality: int | None = DEFAULT_OUTPUT_DIMENSIONALITY,
        timeout: float = 60.0,
        batch_size: int = DEFAULT_BATCH_SIZE,
        max_retries: int = 4,
    ) -> None:
        if not api_key:
            raise EmbeddingError(
                "GEMINI_API_KEY is not set. Add it to .env (see .env.example)."
            )
        if batch_size < 1:
            raise EmbeddingError("batch_size must be >= 1")
        if max_retries < 1:
            raise EmbeddingError("max_retries must be >= 1")
        if (output_dimensionality is not None
                and not 128 <= output_dimensionality <= 3072):
            raise EmbeddingError("output_dimensionality must be between 128 and 3072")
        self._api_key = api_key
        self._model = model.removeprefix("models/")
        self._base_url = base_url.rstrip("/")
        self._output_dimensionality = output_dimensionality
        self._timeout = timeout
        self._batch_size = batch_size
        self._max_retries = max_retries
        self._dimension: int | None = None

    @property
    def name(self) -> str:
        return self._model

    @property
    def dimension(self) -> int:
        if self._dimension is None:
            self.embed(["dimension probe"])
        assert self._dimension is not None
        return self._dimension

    def embed(
        self,
        texts: list[str],
        *,
        purpose: str | None = None,
    ) -> list[list[float]]:
        """Embed texts in input order.

        ``purpose`` is ``"document"`` for ingestion and ``"query"`` for retrieval.
        It selects Gemini's retrieval task type; unknown purposes fail closed.
        """
        if purpose not in (None, "document", "query"):
            raise EmbeddingError(
                "purpose must be 'document', 'query', or None (no fallback)"
            )
        if not texts:
            return []
        task_type = {
            "document": "RETRIEVAL_DOCUMENT",
            "query": "RETRIEVAL_QUERY",
        }.get(purpose)
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._batch_size):
            batch = texts[start:start + self._batch_size]
            vectors.extend(self._embed_batch(batch, task_type=task_type, purpose=purpose))
        return vectors

    def _embed_batch(
        self,
        batch: list[str],
        *,
        task_type: str | None,
        purpose: str | None,
    ) -> list[list[float]]:
        requests = []
        for text in batch:
            payload_text = text
            request: dict = {
                "model": f"models/{self._model}",
                "content": {"parts": [{"text": payload_text}]},
            }
            if self._model == "gemini-embedding-001":
                if task_type:
                    request["taskType"] = task_type
            elif self._model.startswith("gemini-embedding-2"):
                # Embeddings 2 uses task instructions in text, not taskType.
                if purpose == "document":
                    request["content"]["parts"][0]["text"] = f"title: none | text: {text}"
                elif purpose == "query":
                    request["content"]["parts"][0]["text"] = (
                        f"task: search result | query: {text}"
                    )
            if self._output_dimensionality is not None:
                request["output_dimensionality"] = self._output_dimensionality
            requests.append(request)

        resp = self._post_with_retry({"requests": requests})
        if resp.status_code != 200:
            raise EmbeddingError(self._sanitize_error(resp))

        try:
            data = resp.json()
            items = data["embeddings"]
            vectors = [item["values"] for item in items]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise EmbeddingError(
                "Gemini embeddings returned an unexpected response shape"
            ) from exc

        if len(vectors) != len(batch):
            raise EmbeddingError(
                f"Gemini returned {len(vectors)} embeddings for {len(batch)} inputs"
            )
        dims = {len(v) for v in vectors}
        if len(dims) != 1:
            raise EmbeddingError("Gemini returned inconsistent embedding dimensions")
        dim = dims.pop()
        if dim == 0:
            raise EmbeddingError("Gemini returned an empty embedding vector")
        if self._output_dimensionality is not None and dim != self._output_dimensionality:
            raise EmbeddingError(
                f"Gemini returned dimension {dim}, requested {self._output_dimensionality}"
            )
        if self._dimension is None:
            self._dimension = dim
        elif dim != self._dimension:
            raise EmbeddingError(
                f"embedding dimension changed from {self._dimension} to {dim}"
            )
        return [self._normalize(v) for v in vectors]

    @staticmethod
    def _normalize(vector: list[float]) -> list[float]:
        norm = math.sqrt(sum(x * x for x in vector))
        if norm == 0:
            raise EmbeddingError("Gemini returned a zero-norm embedding vector")
        # Required for truncated gemini-embedding-001 vectors; safe for all models.
        return [x / norm for x in vector]

    def _post_with_retry(self, payload: dict) -> httpx.Response:
        """POST with backoff on transient failures. Never switches model."""
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self._api_key,
        }
        last_resp: httpx.Response | None = None
        for attempt in range(self._max_retries):
            try:
                resp = httpx.post(
                    f"{self._base_url}/models/{self._model}:batchEmbedContents",
                    json=payload,
                    headers=headers,
                    timeout=self._timeout,
                    # Ignore malformed Windows proxy env settings (same as other services).
                    trust_env=False,
                )
            except httpx.HTTPError as exc:
                if attempt == self._max_retries - 1:
                    raise EmbeddingError(
                        f"Gemini embeddings request failed: {type(exc).__name__}"
                    ) from exc
                time.sleep(self._backoff(attempt))
                continue

            last_resp = resp
            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt == self._max_retries - 1:
                    break
                time.sleep(self._retry_delay(resp, attempt))
                continue
            return resp
        assert last_resp is not None
        return last_resp

    @staticmethod
    def _backoff(attempt: int) -> float:
        return min(2.0 * (2 ** attempt), 30.0)

    def _retry_delay(self, resp: httpx.Response, attempt: int) -> float:
        retry_after = resp.headers.get("Retry-After")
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
        return f"Gemini embeddings API error {resp.status_code}: {detail}"