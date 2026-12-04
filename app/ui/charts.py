"""Render backend chart specs as dark-themed Plotly figures.

The backend emits validated Plotly-compatible JSON specs. This module only
styles them; it never alters the data or the recommendation.
"""
from __future__ import annotations

from typing import Any, Mapping

import plotly.graph_objects as go

PAPER = "rgba(0,0,0,0)"
GRID = "#272733"
TEXT = "#d7d7e3"
MUTED = "#8f8fa6"
COLORWAY = ("#a855f7", "#38bdf8", "#f472b6", "#34d399", "#fbbf24", "#818cf8")


def to_plotly(figure: Mapping[str, Any] | None, *, height: int = 300) -> go.Figure | None:
    """Convert a backend figure spec into a themed Plotly figure."""
    if not figure:
        return None
    fig = go.Figure(dict(figure))
    fig.update_layout(
        height=height,
        paper_bgcolor=PAPER,
        plot_bgcolor=PAPER,
        colorway=list(COLORWAY),
        font={"color": TEXT, "family": "Inter, system-ui, sans-serif", "size": 11},
        title={"font": {"size": 13, "color": TEXT}, "x": 0.02, "xanchor": "left"},
        margin={"l": 48, "r": 18, "t": 42, "b": 42},
        hovermode="closest",
        legend={"orientation": "h", "y": -0.22, "font": {"color": MUTED}},
        xaxis={"gridcolor": GRID, "zerolinecolor": GRID, "linecolor": GRID, "automargin": True},
        yaxis={"gridcolor": GRID, "zerolinecolor": GRID, "linecolor": GRID, "automargin": True},
    )
    for trace in fig.data:
        kind = str(getattr(trace, "type", "")).lower()
        if kind == "pie":
            trace.update(textinfo="percent+label", hole=0.0)
        elif kind == "scatter":
            trace.update(
                marker_color=COLORWAY[0],
                marker_line_color="rgba(0,0,0,0)",
                line_color=COLORWAY[0],
                cliponaxis=False,
            )
        elif kind == "bar":
            trace.update(marker_color=COLORWAY[0], cliponaxis=False)
    return fig
