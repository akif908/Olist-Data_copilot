"""Streamlit presentation layer.

This package sits on top of the completed backend and never modifies it.
Modules:
    data     — pure helpers (no Streamlit imports), usable in tests
    charts   — convert backend chart specs to Plotly figures
    theme    — dark theme tokens and CSS
    services — adapters that call the stable backend pipeline
    view     — Streamlit rendering components
"""
