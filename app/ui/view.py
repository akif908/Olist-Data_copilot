"""Streamlit rendering components for the analytics dashboard.

Everything here calls the completed backend through ``app.ui.services`` and
``app.ui.data``. No SQL validation, execution or business logic is duplicated.
"""
from __future__ import annotations

import html
from functools import lru_cache
from typing import Any

import pandas as pd
import streamlit as st

from app.agent.sql_generator import KnowledgeBase
from app.analysis.charts import build_chart
from app.analysis.formatting import infer_column_kind
from app.analysis.tables import build_table
from app.ui import data, services
from app.ui.charts import to_plotly
from app.ui.data import ChartPanel, KpiCard
from app.ui.theme import inject_css, kpi_card_html, status_badge

NAV = (
    ("overview", "🏠", "Overview"),
    ("results", "📊", "Results & provenance"),
    ("history", "🕘", "Query history"),
    ("settings", "⚙️", "Configuration"),
)
SAMPLES = (
    "How many orders are in the database?",
    "What is the average order value?",
    "Which five product categories generated the highest revenue?",
    "Show order counts month by month",
)
ROW_OPTIONS = (20, 50, 100, 500, 1000)


@lru_cache(maxsize=1)
def _kb() -> KnowledgeBase:
    return KnowledgeBase.load()


def init_state() -> None:
    """Initialize per-session UI state exactly once."""
    defaults: dict[str, Any] = {
        "view": "overview",
        "messages": [],
        "history": [],
        "history_objects": [],
        "active_result": None,
        "active_analysis": None,
        "use_rag": True,
        "k": 8,
        "max_rows": 100,
        "date_preset": "All",
        "category_filter": "All",
        "chat_draft": "",
    }
    for key, value in defaults.items():
        st.session_state.setdefault(key, value)


def render_app() -> None:
    """Render the three-column dashboard shell."""
    inject_css()
    init_state()
    rail, content, chat = st.columns([0.18, 3.0, 1.55], gap="small")
    with rail:
        _render_rail()
    with content:
        view = st.session_state.view
        baseline = data.load_baseline()
        if view == "results":
            _render_results(baseline)
        elif view == "history":
            _render_history()
        elif view == "settings":
            _render_settings()
        else:
            _render_overview(baseline)
    with chat:
        _render_chat()


# ---------------------------------------------------------------------------
# Shell
# ---------------------------------------------------------------------------


def _render_rail() -> None:
    st.markdown("### ◈")
    st.markdown("---")
    for key, icon, label in NAV:
        if st.button(icon, key=f"nav_{key}", help=label, width="stretch"):
            st.session_state.view = key
            st.rerun()
    st.markdown("---")
    if st.button("ℹ️", key="nav_info", help="Configuration & deployment"):
        st.session_state.view = "settings"
        st.rerun()


def _header(title: str, subtitle: str, *, refresh: bool = True) -> None:
    left, right = st.columns([5, 1])
    with left:
        st.markdown(
            f'<div class="copilot-title">{html.escape(title)}</div>'
            f'<div class="copilot-sub">{html.escape(subtitle)}</div>',
            unsafe_allow_html=True,
        )
    with right:
        if refresh and st.button("↻ Refresh", key=f"refresh_{title}", width="stretch"):
            st.rerun()
    st.markdown("---")


# ---------------------------------------------------------------------------
# Overview
# ---------------------------------------------------------------------------


def _render_overview(baseline: data.BaselineDashboard) -> None:
    _header(
        "Olist Analytics",
        "Verified SQL · Brazilian e-commerce · read-only execution",
    )
    _render_filters(baseline)

    kpis = _active_kpis(baseline)
    st.markdown("#### Key metrics")
    cols = st.columns(max(1, min(4, len(kpis))))
    for col, kpi in zip(cols, kpis):
        with col:
            st.markdown(
                kpi_card_html(
                    kpi.label,
                    kpi.value,
                    sql=kpi.sql,
                    unit=kpi.unit,
                    badge="SQL",
                ),
                unsafe_allow_html=True,
            )
    with st.expander("KPI definitions & source SQL", expanded=False):
        for kpi in kpis:
            st.markdown(f"**{html.escape(kpi.label)}**")
            st.code(kpi.sql or "-- no SQL recorded", language="sql")

    if baseline.mini_kpis:
        st.markdown("#### Health metrics")
        cols = st.columns(max(1, min(4, len(baseline.mini_kpis))))
        for col, kpi in zip(cols, baseline.mini_kpis):
            with col:
                st.markdown(
                    kpi_card_html(kpi.label, kpi.value, sql=kpi.sql, unit=kpi.unit, small=True),
                    unsafe_allow_html=True,
                )

    st.markdown("#### Analytics")
    panels: list[ChartPanel] = []
    live_panel = data.panel_from_result(
        st.session_state.active_result, st.session_state.active_analysis
    )
    if live_panel is not None:
        panels.append(live_panel)
    panels.extend(baseline.charts)
    cols = st.columns(2)
    for index, panel in enumerate(panels[:2]):
        with cols[index % 2]:
            _render_panel(panel)

    _render_active_banner()
    _render_sample_questions()


def _render_filters(baseline: data.BaselineDashboard) -> None:
    st.markdown(
        '<span class="copilot-label">Filters</span> '
        '<span class="copilot-note">display-only — the executed SQL is never changed</span>',
        unsafe_allow_html=True,
    )
    presets = st.columns(len(data.DATE_PRESETS), gap="xxsmall")
    for col, preset in zip(presets, data.DATE_PRESETS):
        if col.button(
            preset,
            key=f"preset_{preset}",
            type="primary" if st.session_state.date_preset == preset else "secondary",
            width="stretch",
        ):
            st.session_state.date_preset = preset
            st.rerun()

    options = ("All",) + tuple(baseline.category_options)
    current = st.session_state.category_filter
    index = options.index(current) if current in options else 0
    choice = st.selectbox("Category", options, index=index, key="category_select")
    if choice != st.session_state.category_filter:
        st.session_state.category_filter = choice
        st.rerun()


def _active_kpis(baseline: data.BaselineDashboard) -> tuple[KpiCard, ...]:
    """Prefer live KPIs from the latest verified answer; fall back to verified baselines."""
    analysis = st.session_state.active_analysis
    result = st.session_state.active_result
    if analysis is not None and analysis.kpis and result is not None:
        live = tuple(
            KpiCard(
                id=f"live-{i}",
                label=kpi.label,
                value=kpi.value,
                raw=kpi.raw_value,
                kind=kpi.kind,
                sql=result.sql or "",
                unit=kpi.unit,
                duration_ms=result.duration_ms,
            )
            for i, kpi in enumerate(analysis.kpis)
        )
        # Keep a stable four-card grid: top up with verified reference KPIs
        # when a live answer returns a single scalar.
        merged = list(live)
        seen = {kpi.label for kpi in live}
        for kpi in baseline.kpis:
            if kpi.label not in seen and len(merged) < 4:
                merged.append(kpi)
                seen.add(kpi.label)
        return tuple(merged)
    return baseline.kpis


def _render_panel(panel: ChartPanel) -> None:
    """Render one chart card with SQL provenance and display-only filters."""
    st.markdown(
        f'<div class="copilot-card">'
        f'<div class="copilot-card-head">'
        f'<span class="copilot-label">{html.escape(panel.title[:90])}</span>'
        f'<span class="copilot-badge">SQL</span>'
        f'</div></div>',
        unsafe_allow_html=True,
    )

    df = pd.DataFrame(list(panel.rows), columns=list(panel.columns))
    kinds = tuple(
        infer_column_kind(column, [row[i] for row in panel.rows])
        for i, column in enumerate(panel.columns)
    )
    date_col = data.find_date_column(panel.columns, kinds)
    category_col = data.find_category_column(panel.columns, kinds)
    if category_col == date_col:
        category_col = None
    category = st.session_state.category_filter
    if category_col and category not in set(df[category_col].astype(str)):
        category = "All"
    filtered, label = data.apply_filters(
        df,
        date_column=date_col,
        date_preset=st.session_state.date_preset,
        category_column=category_col,
        category=category,
    )

    figure = panel.chart.spec.figure if panel.chart.spec is not None else None
    if (st.session_state.date_preset != "All" or category != "All") and not filtered.empty:
        table = build_table(
            tuple(str(c) for c in filtered.columns),
            tuple(tuple(row) for row in filtered.itertuples(index=False, name=None)),
            metrics_used=panel.metrics,
            glossary=_kb().glossary,
        )
        rebuilt = build_chart(table, panel.question)
        figure = rebuilt.spec.figure if rebuilt.spec is not None else None

    fig = to_plotly(figure, height=300)
    if fig is not None:
        st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
    else:
        st.info(panel.chart.reason or "No chart available for this result.")
        st.dataframe(filtered.head(10), width="stretch", hide_index=True)
    st.caption(f"{len(filtered)} row(s) · {label} · display-only filters")

    with st.expander("SQL & provenance", expanded=False):
        st.code(panel.sql or "-- no SQL recorded", language="sql")
        st.caption(f"Source question: {panel.question}")
        if panel.duration_ms is not None:
            st.caption(f"Verified execution: {panel.duration_ms:.1f} ms")


def _render_active_banner() -> None:
    result = st.session_state.active_result
    if result is None:
        return
    st.markdown(
        f'<div class="copilot-card">Latest answer {status_badge(result.status)} '
        f'<span class="copilot-note">{html.escape(result.question[:140])}</span></div>',
        unsafe_allow_html=True,
    )
    if st.button("Open full results →", key="open_results"):
        st.session_state.view = "results"
        st.rerun()


def _render_sample_questions() -> None:
    st.markdown("#### Try a question")
    cols = st.columns(2)
    for index, question in enumerate(SAMPLES):
        if cols[index % 2].button(f"↗ {question[:52]}", key=f"sample_{index}", width="stretch"):
            st.session_state.chat_draft = question
            st.rerun()


# ---------------------------------------------------------------------------
# Results & provenance
# ---------------------------------------------------------------------------


def _render_results(baseline: data.BaselineDashboard) -> None:
    result = st.session_state.active_result
    _header(
        "Results & provenance",
        "Interactive tables, validated SQL and retrieved knowledge sources",
    )
    if result is None:
        st.info(
            "No live answer yet. Ask a question in the AI Assistant, or inspect the "
            "verified reference tables below."
        )
        for panel in baseline.charts:
            with st.expander(panel.title, expanded=False):
                frame = pd.DataFrame(list(panel.rows), columns=list(panel.columns))
                st.dataframe(frame, width="stretch", hide_index=True)
                st.code(panel.sql, language="sql")
        return

    st.markdown(
        f'<div class="copilot-card">{status_badge(result.status)} '
        f'<span class="copilot-note">{html.escape(result.question[:160])}</span></div>',
        unsafe_allow_html=True,
    )
    if result.status in {"error", "rejected"}:
        st.error(result.error_message or result.error_code or "The query was not executed.")

    tab_table, tab_chart, tab_sql, tab_sources = st.tabs(
        ["Result table", "Visualization", "SQL", "RAG sources"]
    )
    with tab_table:
        _render_table(result, st.session_state.active_analysis)
    with tab_chart:
        _render_visualization(result, st.session_state.active_analysis)
    with tab_sql:
        _render_sql(result)
    with tab_sources:
        _render_sources(result)


def _render_table(result: Any, analysis: Any | None) -> None:
    frame = data.result_to_dataframe(result)
    if frame.empty:
        st.info("The query returned no rows; there is no table to display.")
        return

    kinds = (
        tuple(analysis.table.kinds)
        if analysis is not None and analysis.table is not None
        else tuple(
            infer_column_kind(c, [row[i] for row in result.rows])
            for i, c in enumerate(result.columns)
        )
    )
    date_col = data.find_date_column(result.columns, kinds)
    category_col = data.find_category_column(result.columns, kinds)
    if category_col == date_col:
        category_col = None

    with st.expander("Filter this table", expanded=False):
        presets = st.columns(len(data.DATE_PRESETS), gap="xxsmall")
        for col, preset in zip(presets, data.DATE_PRESETS):
            if col.button(
                preset,
                key=f"table_preset_{preset}",
                type="primary" if st.session_state.date_preset == preset else "secondary",
            ):
                st.session_state.date_preset = preset
                st.rerun()
        if category_col:
            options = ("All",) + tuple(sorted(set(frame[category_col].astype(str)))[:100])
            current = st.session_state.category_filter
            index = options.index(current) if current in options else 0
            choice = st.selectbox(f"Filter by {category_col}", options, index=index, key="table_category")
            if choice != st.session_state.category_filter:
                st.session_state.category_filter = choice
                st.rerun()

    raw_count = len(frame)
    category = st.session_state.category_filter
    if category_col and category not in set(frame[category_col].astype(str)):
        category = "All"
    filtered, label = data.apply_filters(
        frame,
        date_column=date_col,
        date_preset=st.session_state.date_preset,
        category_column=category_col,
        category=category,
    )
    st.caption(f"{len(filtered)} of {raw_count} row(s) · {label}")
    st.dataframe(filtered, width="stretch", hide_index=True, height=440)
    if result.truncated:
        st.warning(
            f"TRUNCATED — the executor cap is {result.max_rows} rows; "
            "statistics and charts cover only the rows shown."
        )
    st.download_button(
        "Download CSV",
        data=filtered.to_csv(index=False).encode("utf-8"),
        file_name="copilot_results.csv",
        mime="text/csv",
    )


def _render_visualization(result: Any, analysis: Any | None) -> None:
    if analysis is None or analysis.chart.spec is None:
        st.info(
            (analysis.chart.reason if analysis is not None else None)
            or "No chart is available for this result; the formatted table is authoritative."
        )
        if analysis is not None:
            st.markdown(analysis.render(style="markdown", include_chart=False))
        return
    spec = analysis.chart.spec
    fig = to_plotly(spec.figure, height=460)
    if fig is not None:
        st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
    st.caption(spec.recommendation.reason)
    with st.expander("Chart JSON spec", expanded=False):
        st.code(spec.to_json(), language="json")


def _render_sql(result: Any) -> None:
    st.markdown(
        '<span class="copilot-badge copilot-badge-ok">L2 validated</span> '
        '<span class="copilot-badge copilot-badge-info">read-only role</span> '
        '<span class="copilot-badge">original SQL — never rewritten</span>',
        unsafe_allow_html=True,
    )
    details = {
        "Status": result.status,
        "Model": result.model or "—",
        "Tables": ", ".join(result.tables_used) or "—",
        "Metrics": ", ".join(result.metrics_used) or "—",
        "Rows": str(result.row_count),
        "Truncated": "yes" if result.truncated else "no",
        "Duration": f"{result.duration_ms:.1f} ms" if result.duration_ms is not None else "—",
        "Prompt tokens": str(result.prompt_tokens) if result.prompt_tokens is not None else "—",
        "Completion tokens": (
            str(result.completion_tokens) if result.completion_tokens is not None else "—"
        ),
    }
    cols = st.columns(3)
    for index, (key, value) in enumerate(details.items()):
        with cols[index % 3]:
            st.markdown(f"**{key}**  \n`{value}`")
    st.code(result.sql or "-- no SQL was executed", language="sql")
    if result.explanation:
        st.markdown(f"**Explanation:** {html.escape(result.explanation)}")
    if result.unsupported_reason:
        st.warning(html.escape(result.unsupported_reason))


def _render_sources(result: Any) -> None:
    if not result.retrieval_sources:
        st.info(
            "RAG was not enabled for this question. Enable it in the AI Assistant "
            "options to ground generation in retrieved knowledge."
        )
        return
    st.markdown(
        f"**{len(result.retrieval_sources)} retrieved knowledge chunks** "
        "(labels come from the pipeline; text is read from the local verified knowledge base)."
    )
    for source in data.source_details(result.retrieval_sources):
        label = f"[{source['rank']}] {source['type']}:{source['source_id']}"
        with st.expander(label, expanded=source["rank"] == 1):
            if source["tables"]:
                st.caption(f"Tables: {source['tables']}")
            if source["metrics"]:
                st.caption(f"Metrics: {source['metrics']}")
            st.code(source["text"], language="text")


# ---------------------------------------------------------------------------
# History & configuration
# ---------------------------------------------------------------------------


def _render_history() -> None:
    _header("Query history", "This session's questions, outcomes and executed SQL")
    entries = st.session_state.history
    if not entries:
        st.info("No questions asked yet in this session.")
        return
    st.dataframe(
        data.history_to_dataframe(entries),
        width="stretch",
        hide_index=True,
        height=380,
    )
    labels = [f"{i + 1}. {entry['question'][:70]}" for i, entry in enumerate(entries)]
    choice = st.selectbox("Select an answer to inspect", labels, key="history_choice")
    index = labels.index(choice)
    cols = st.columns(3)
    if cols[0].button("Load into dashboard", width="stretch"):
        result, analysis = st.session_state.history_objects[index]
        st.session_state.active_result = result
        st.session_state.active_analysis = analysis
        st.session_state.view = "results"
        st.rerun()
    if cols[1].button("Download history (CSV)", width="stretch"):
        frame = pd.DataFrame(entries)
        st.download_button(
            "Save CSV",
            data=frame.to_csv(index=False).encode("utf-8"),
            file_name="copilot_query_history.csv",
            mime="text/csv",
            key="history_download",
        )
    if cols[2].button("Clear session history", width="stretch"):
        st.session_state.history = []
        st.session_state.history_objects = []
        st.rerun()


def _render_settings() -> None:
    _header("Configuration", "Non-secret runtime facts and deployment notes")
    status = services.backend_status()
    cols = st.columns(2)
    for index, (key, value) in enumerate(status.items()):
        with cols[index % 2]:
            st.markdown(f"**{key}**  \n`{html.escape(str(value))}`")
    st.markdown("---")
    st.markdown("### Verified pipeline")
    st.code(
        "question → RAG retrieval → SQL generation → L2 SQLGlot validation → "
        "L4 read-only execution → analysis → sanitized audit"
    )
    st.markdown("### Run locally")
    st.code("pip install -r requirements-ui.txt\nstreamlit run streamlit_app.py")
    st.markdown("### Deploy")
    st.markdown(
        "Set `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, `PGPASSWORD`, "
        "`PG_RO_USER`, `PG_RO_PASSWORD`, `LLM_PROVIDER`, `GROQ_API_KEY`, "
        "`GROQ_MODEL`, `EMBEDDING_PROVIDER`, `GEMINI_API_KEY`, "
        "`GEMINI_EMBEDDING_MODEL` and `RAG_COLLECTION` in the deployment "
        "environment or Streamlit secrets. Never commit `.env`."
    )
    st.markdown(
 '<span class="copilot-note">UI layer only — the backend pipeline, validator, '
 "executor and knowledge base are used unchanged.</span>",
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# Chat panel
# ---------------------------------------------------------------------------


def _render_chat() -> None:
    st.markdown(
        '<div class="copilot-card-head">'
        '<span class="copilot-label">✨ AI Assistant</span>'
        '<span class="copilot-badge copilot-badge-ok">verified</span></div>',
        unsafe_allow_html=True,
    )
    st.caption("Retrieval → validation → read-only execution")

    with st.container(height=430, border=True):
        messages = st.session_state.messages
        if not messages:
            st.chat_message("assistant").markdown(
                "Ask a question about the Olist dataset. Every answer is grounded "
                "in verified knowledge and executed read-only."
            )
        for message in messages:
            with st.chat_message(message["role"]):
                st.markdown(message["text"])

    sample_cols = st.columns(3)
    for index, question in enumerate(SAMPLES[:3]):
        if sample_cols[index].button(
            ["Orders", "AOV", "Categories"][index],
            key=f"chat_sample_{index}",
            width="stretch",
        ):
            st.session_state.chat_draft = question
            st.rerun()

    with st.popover("⚙ Options", width="stretch"):
        st.checkbox("RAG grounding", key="use_rag")
        st.slider("Retrieved chunks (k)", 1, 16, key="k")
        st.selectbox("Max rows", list(ROW_OPTIONS), key="max_rows")
        st.caption("Filters and options affect display only; SQL safety is unchanged.")

    with st.form("chat_form", clear_on_submit=True):
        draft = st.text_input(
            "Question",
            key="chat_draft",
            label_visibility="collapsed",
            placeholder="Describe what you want to analyse…",
        )
        submitted = st.form_submit_button("➤  Ask", width="stretch")
    if submitted and draft and draft.strip():
        _process_question(draft.strip())


def _process_question(question: str) -> None:
    """Run one verified question and record it in chat + history."""
    st.session_state.messages.append({"role": "user", "text": html.escape(question)})
    with st.spinner("Running verified pipeline…"):
        response = services.ask(
            question,
            use_rag=bool(st.session_state.use_rag),
            k=int(st.session_state.k),
            max_rows=int(st.session_state.max_rows),
        )
    result = response.result

    # Keep the latest answer inspectable for every status, not just success:
    # unsupported / rejected / error answers still carry SQL and RAG provenance.
    st.session_state.active_result = result
    st.session_state.active_analysis = response.analysis

    if result.status == "ok":
        answer = (
            f"**Verified result** · {result.row_count} row(s) · "
            f"{result.duration_ms:.0f} ms" if result.duration_ms is not None
            else f"**Verified result** · {result.row_count} row(s)"
        )
        if result.explanation:
            answer += f"\n\n{html.escape(result.explanation[:320])}"
        if result.sql:
            sql_preview = result.sql if len(result.sql) <= 500 else result.sql[:500] + " …"
            answer += f"\n\n```sql\n{sql_preview}\n```"
        answer += "\n\nDashboard updated with this result."
    elif result.status == "unsupported":
        answer = (
            "**Not answerable from this database.** "
            + html.escape(result.unsupported_reason or "No supported metric was found.")
            + "\n\nNo SQL was generated or executed — the copilot refuses to guess "
            "a value the data cannot support."
        )
    else:
        answer = (
            f"**{result.status.upper()}** "
            f"[{html.escape(result.error_code or 'error')}] "
            + html.escape(result.error_message or "The query was not executed.")
        )

    if result.retrieval_sources:
        preview = ", ".join(
            f"`{html.escape(source)}`" for source in result.retrieval_sources[:4]
        )
        extra = (
            f" (+{len(result.retrieval_sources) - 4} more)"
            if len(result.retrieval_sources) > 4 else ""
        )
        answer += (
            f"\n\n🎯 {len(result.retrieval_sources)} knowledge sources retrieved: "
            f"{preview}{extra}\n\nOpen **Results → RAG sources** for the full verified text."
        )

    st.session_state.messages.append(
        {"role": "assistant", "text": answer, "status": result.status}
    )
    st.session_state.history.append(
        data.new_history_entry(
            question,
            result,
            rag=response.rag_used,
            k=int(st.session_state.k),
            max_rows=int(st.session_state.max_rows),
        )
    )
    st.session_state.history_objects.append((result, response.analysis))
    st.rerun()
