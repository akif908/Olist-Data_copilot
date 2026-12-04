"""Streamlit entry point for the Olist analytics copilot.

Usage:
    streamlit run streamlit_app.py

The UI is a thin layer over the completed backend. Secrets can be supplied via
.env (local) or Streamlit secrets / environment variables (deployment).
"""
from __future__ import annotations

import os

import streamlit as st

st.set_page_config(
    page_title="Olist Analytics Copilot",
    page_icon="◈",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# Streamlit Cloud stores secrets in st.secrets rather than .env. Inject them
# into os.environ BEFORE importing backend modules so app.config sees them.
_SECRET_KEYS = (
    "PGHOST", "PGPORT", "PGDATABASE", "PGUSER", "PGPASSWORD",
    "PG_RO_USER", "PG_RO_PASSWORD",
    "LLM_PROVIDER", "GROQ_API_KEY", "GROQ_MODEL", "GROQ_BASE_URL",
    "EMBEDDING_PROVIDER", "GEMINI_API_KEY", "GEMINI_EMBEDDING_MODEL",
    "GEMINI_EMBEDDING_API_KEY", "GEMINI_EMBEDDING_BASE_URL",
    "RAG_COLLECTION",
)


def _inject_secrets() -> None:
    """Copy deployment secrets into the environment without overwriting local values."""
    try:
        secrets = st.secrets
        for key in _SECRET_KEYS:
            if key in secrets and key not in os.environ:
                os.environ[key] = str(secrets[key])
    except Exception:
        # No secrets.toml in this deployment — .env / environment is used.
        return


_inject_secrets()

from app.ui.view import render_app  # noqa: E402  (must follow secret injection)

if __name__ == "__main__":
    render_app()
