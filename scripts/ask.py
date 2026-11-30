"""Ask the copilot a natural-language question (end-to-end, Phase 5 Step 6).

The question runs through the complete verified pipeline:

    question -> RAG retrieval (--rag) -> SQL generation -> SQL validation
    -> safe read-only execution -> result formatting -> audit events

Generated SQL is executed ONLY through the safe executor on the dedicated
read-only role (copilot_ro), never through the admin connection. Validation
cannot be bypassed from this path, and failure output is sanitized
(no secrets, no raw database errors). The Phase 3 dev-only --execute flag is
gone: execution is now always the safe, audited pipeline path.

Phase 4: --rag grounds generation in retrieved knowledge (top-k chunks) instead
of the full knowledge base, and prints the retrieved sources for inspection.

Usage:
    python -m scripts.ask "How many orders are in the database?"
    python -m scripts.ask "Top five categories by revenue?" --max-rows 10
    python -m scripts.ask "What is the average order value?" --rag
    python -m scripts.ask --list-models        # available Groq models
"""
from __future__ import annotations

import argparse

import httpx

from app.agent.pipeline import format_result, run_pipeline
from app.config import LLMSettings
from app.llm.base import LLMError
from app.llm.provider_factory import create_llm_service
from app.llm.groq import DEFAULT_BASE_URL
from app.rag.retriever import RetrievalError, Retriever


def list_models() -> None:
    """List Groq models with the configured key. No provider fallback."""
    settings = LLMSettings.from_env()
    if not settings.api_key:
        raise SystemExit("GROQ_API_KEY is not set. Add it to .env (see .env.example).")
    base_url = (settings.base_url or DEFAULT_BASE_URL).rstrip("/")
    resp = httpx.get(
        f"{base_url}/models",
        headers={"Authorization": f"Bearer {settings.api_key}"},
        timeout=30.0,
        trust_env=False,
    )
    if resp.status_code != 200:
        raise SystemExit(f"Groq models API error {resp.status_code}: check GROQ_API_KEY")
    for model in resp.json().get("data", []):
        ctx = model.get("context_window") or model.get("context_length")
        suffix = f"  (ctx {ctx})" if ctx else ""
        print(f"{model['id']}{suffix}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question", nargs="*", help="natural-language question")
    parser.add_argument("--max-rows", type=int, default=20,
                        help="rows to display (hard executor cap is 1000)")
    parser.add_argument("--rag", action="store_true",
                        help="ground generation in retrieved knowledge (Phase 4)")
    parser.add_argument("--k", type=int, default=8,
                        help="number of knowledge chunks to retrieve with --rag")
    parser.add_argument("--analysis", action="store_true",
                        help="show formatted table, KPIs, summary and chart spec (Phase 7)")
    parser.add_argument("--table-style", choices=("text", "markdown"), default="text",
                        help="table style used with --analysis")
    parser.add_argument("--list-models", action="store_true",
                        help="list available Groq models and exit")
    args = parser.parse_args()

    if args.list_models:
        list_models()
        return
    if not args.question:
        parser.error("a question is required (or use --list-models)")

    question = " ".join(args.question)
    try:
        # Construction only — service/config errors. Pipeline runtime failures
        # are returned as sanitized statuses by run_pipeline, never raised.
        llm = create_llm_service()
        retriever = Retriever() if args.rag else None
    except LLMError as exc:
        raise SystemExit(f"LLM error: {exc}")
    except RetrievalError as exc:
        raise SystemExit(f"Retrieval error: {exc}")

    result = run_pipeline(
        question, llm, retriever=retriever, k=args.k, max_rows=args.max_rows
    )
    print(format_result(result))
    if args.analysis:
        from app.analysis.analysis import analyze_result

        analysis = analyze_result(result)
        if analysis is not None:
            print()
            print(analysis.render(style=args.table_style))


if __name__ == "__main__":
    main()