"""Dark dashboard theme tokens and small HTML helpers."""
from __future__ import annotations

import html
from typing import Any

PRIMARY = "#a855f7"
CYAN = "#38bdf8"
SUCCESS = "#34d399"
WARNING = "#fbbf24"
ERROR = "#f87171"
MUTED = "#8f8fa6"

CSS = """
<style>
  .copilot-title { font-size: 1.35rem; font-weight: 700; letter-spacing: -0.02em; }
  .copilot-sub { color: #8f8fa6; font-size: 0.78rem; margin-top: 0.15rem; }
  .copilot-card {
    background: #17171f;
    border: 1px solid #262633;
    border-radius: 12px;
    padding: 0.85rem 1rem;
    margin-bottom: 0.6rem;
  }
  .copilot-kpi-card { min-height: 104px; }
  .copilot-card-head {
    display: flex; align-items: center; justify-content: space-between;
    gap: 0.5rem; margin-bottom: 0.35rem;
  }
  .copilot-label { font-size: 0.72rem; font-weight: 600; color: #b9b9c8; letter-spacing: 0.01em; }
  .copilot-kpi {
    font-size: 1.85rem; line-height: 1.15; font-weight: 700;
    color: #c084fc; letter-spacing: -0.03em;
    font-variant-numeric: tabular-nums;
  }
  .copilot-kpi-small { font-size: 1.15rem; font-weight: 650; color: #e2e2ea; }
  .copilot-unit { font-size: 0.68rem; color: #8f8fa6; margin-left: 0.35rem; }
  .copilot-badge {
    display: inline-block; font-size: 0.62rem; font-family: ui-monospace, monospace;
    color: #9b9bb0; border: 1px solid #333344; border-radius: 5px;
    padding: 0.08rem 0.35rem; white-space: nowrap;
  }
  .copilot-badge-ok { color: #34d399; border-color: #1f5a43; }
  .copilot-badge-error { color: #f87171; border-color: #6b2b2b; }
  .copilot-badge-info { color: #38bdf8; border-color: #23506b; }
  .copilot-rail [data-testid="stButton"] button {
    min-width: 2.6rem; height: 2.6rem; padding: 0; font-size: 1.1rem;
    border-radius: 10px; background: #17171f; border: 1px solid #262633;
  }
  .copilot-rail [data-testid="stButton"] button:hover { border-color: #a855f7; }
  .copilot-note { color: #8f8fa6; font-size: 0.72rem; }
  .copilot-source {
    border-left: 2px solid #a855f7; padding: 0.15rem 0.6rem; margin: 0.35rem 0;
    color: #c9c9d6; font-size: 0.8rem;
  }
  /* Do NOT override .block-container padding: Streamlit reserves header
     clearance there. Use [theme] paddingTop in .streamlit/config.toml. */
</style>
"""


def inject_css() -> None:
    """Inject the dashboard stylesheet (call once per render)."""
    import streamlit as st

    st.markdown(CSS, unsafe_allow_html=True)


def kpi_card_html(
    label: str,
    value: str,
    *,
    sql: str = "",
    unit: str = "",
    small: bool = False,
    badge: str = "SQL",
) -> str:
    """Build a KPI tile. Values are escaped; SQL is shown as a badge only."""
    value_class = "copilot-kpi-small" if small else "copilot-kpi"
    unit_html = f'<span class="copilot-unit">{html.escape(unit)}</span>' if unit else ""
    badge_html = f'<span class="copilot-badge">{html.escape(badge)}</span>' if sql else ""
    return (
        '<div class="copilot-card copilot-kpi-card">'
        '<div class="copilot-card-head">'
        f'<span class="copilot-label">{html.escape(label)}</span>{badge_html}'
        "</div>"
        f'<div class="{value_class}">{html.escape(value)}{unit_html}</div>'
        "</div>"
    )


def status_badge(status: str) -> str:
    """Map a pipeline status to a small HTML badge."""
    tone = {
        "ok": "copilot-badge-ok",
        "unsupported": "copilot-badge-info",
        "rejected": "copilot-badge-error",
        "error": "copilot-badge-error",
    }.get(status, "")
    return f'<span class="copilot-badge {tone}">{html.escape(status.upper())}</span>'
