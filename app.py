"""Local research dashboard for the validated UK MacroPredict exports."""

from datetime import datetime
from html import escape
import sqlite3
from zoneinfo import ZoneInfo

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from src.config import BANK_RATE, CPI, CPI_INDEX, PROJECT_ROOT, PUBLIC_FOLDER
from src import analysis_view, forecast_view
from src.dashboard_data import (
    INDICATORS,
    Measure,
    comparison_value,
    date_range,
    freshness_matches,
    range_statistics,
    read_freshness,
    read_indicator_csv,
    release_check_due,
)
from src.economic_analysis import build_monthly_dataset, dataset_metadata
from src.project_update import published_data
from src.snapshot_manifest import verify_manifest


TIME_RANGES = {"1 year": 1, "3 years": 3, "5 years": 5, "10 years": 10, "All history": None}
SECTIONS = ("Overview", "Economic indicators", "Analysis", "Data and methodology", "Forecasts")
BLUE = "#285B91"


@st.cache_data(show_spinner=False, max_entries=32)
def cached_csv(path, dates, columns, monthly, file_revision):
    return read_indicator_csv(path, dates, columns, monthly=monthly)


@st.cache_data(show_spinner=False, max_entries=24)
def cached_freshness(path, file_revision):
    return read_freshness(path)


def revision(path):
    info = path.stat()
    return info.st_mtime_ns, info.st_size


def read_local(path, reader, *args):
    folder = st.session_state.get("published_data_folder")
    if folder is not None:
        path = folder / path.name
    try:
        return reader(path, *args, revision(path)), None
    except FileNotFoundError:
        if st.session_state.get("public_dashboard"):
            return None, "An observation file is unavailable in this public snapshot."
        return None, f"{path.name} is missing. Run `.venv/bin/python -m src.project_update update` to regenerate the exports."
    except (OSError, ValueError, TypeError) as error:
        if st.session_state.get("public_dashboard"):
            return None, "An observation file could not be validated in this public snapshot."
        return None, f"{path.name} could not be loaded. {error} Run `.venv/bin/python -m src.project_update update`."


def load_series(indicator):
    columns = [measure.column for measure in indicator.measures]
    if indicator.comparison_column and indicator.comparison_column not in columns:
        columns.append(indicator.comparison_column)
    if indicator.rolling:
        return read_local(indicator.source["analysis_file"], cached_csv, "window_end", tuple(columns), True)
    return read_local(indicator.source["analysis_file"], cached_csv, "date", tuple(columns), True)


def load_bank_daily():
    return read_local(BANK_RATE["data_file"], cached_csv, "date", ("bank_rate_pct",), False)


def heading(title, description=""):
    detail = f'<p class="mp-intro">{escape(description)}</p>' if description else ""
    st.html(f'<h1 class="mp-title">{escape(title)}</h1>{detail}')


def section(title):
    st.html(f'<div class="mp-divider"></div><h2 class="mp-section">{escape(title)}</h2>')


def metric_grid(items, *, stats=False):
    cells = []
    for name, value, unit, period, change in items:
        suffix = f" <small>{escape(unit)}</small>" if unit else ""
        detail = f'<div class="mp-compare">{escape(change)}</div>' if change else ""
        cells.append(f'<div class="mp-cell"><div class="mp-metric-name">{escape(name)}</div>'
                     f'<div class="mp-number">{escape(value)}{suffix}</div>'
                     f'<div class="mp-meta">{escape(period)}</div>{detail}</div>')
    kind = "mp-grid mp-stats" if stats else "mp-grid"
    st.html(f'<div class="{kind}">{"".join(cells)}</div>')


def plot_series(indicator, frame, measure, *, compact=False):
    df = frame.dropna(subset=[measure.column])
    if df.empty:
        st.info("This measure is unavailable in the selected period.")
        return

    st.html(f'<h3 class="mp-chart-title">{escape(measure.label)}</h3>')
    axis = indicator.source["unit"] if measure.unit == "" else "%"
    if indicator.key == "unemployment":
        axis = "% of active population"
    labels = [indicator.period_label(row) for _, row in df.iterrows()]
    chart = go.Figure(go.Scatter(
        x=df[indicator.period_end], y=df[measure.column], customdata=labels,
        mode="lines" if len(df) > 1 else "markers", line={"color": BLUE, "width": 2.2},
        hovertemplate=f"%{{customdata}}<br>%{{y:.{measure.digits}f}}{measure.unit}<extra></extra>",
    ))
    chart.update_layout(
        template="none", height=260 if compact else 385,
        margin={"l": 14, "r": 17, "t": 18, "b": 16},
        font={"family": "system-ui, sans-serif", "size": 12, "color": "#43566e"},
        paper_bgcolor="#fbfcfd", plot_bgcolor="#fbfcfd", hovermode="closest", showlegend=False,
        xaxis={"type": "date", "showgrid": False, "showline": True, "linecolor": "#d6dfe9", "automargin": True},
        yaxis={"title": axis, "gridcolor": "#e2e8ef", "zerolinecolor": "#a5b4c6", "automargin": True},
        hoverlabel={"bgcolor": "#ffffff", "bordercolor": "#b8c7d7", "font_color": "#17283f"},
    )
    if not compact:
        chart.update_xaxes(title="Window ending" if indicator.rolling else "Reference period")
    if measure.column == "inflation_rate":
        chart.add_hline(y=CPI["target"], line_dash="dot", line_color="#667b93", line_width=1,
                        annotation_text=f"{CPI['target']:g}% target", annotation_font_size=11)
    st.plotly_chart(chart, width="stretch", theme=None, key=f"chart-{indicator.key}-{measure.column}-{compact}",
                    config={"displayModeBar": False, "responsive": True, "scrollZoom": False},
                    alt=f"{measure.label}, {indicator.geography}, {labels[0]} to {labels[-1]}")
    source = "Bank of England" if indicator.key == "bank" else "ONS"
    source += f" · {indicator.source['series_id']}"
    if measure.column == "estimated_real_regular_pay_growth_pct":
        source += f" + {CPI_INDEX['series_id']}"
    if measure.column == "backward_looking_real_bank_rate_pct":
        source += f" + ONS {CPI['series_id']}"
    st.html(f'<p class="mp-chart-caption">{escape(source)}</p>')


def render_overview():
    heading("Economic overview", "Six indicators tracking prices, output, the labour market, policy rates and spending.")
    data = {}
    items, issues = [], []
    daily, daily_error = load_bank_daily()
    for key, indicator in INDICATORS.items():
        frame, issue = load_series(indicator)
        if issue:
            issues.append(issue)
        if frame is None and (key != "bank" or daily is None):
            items.append((indicator.title, "Unavailable", "", indicator.geography, ""))
            continue
        data[key] = frame
        if key == "bank" and daily is not None:
            row = daily.iloc[-1]
            period = f"{row['date']:%d %b %Y} · Daily"
        else:
            row = frame.iloc[-1]
            period = f"{indicator.period_label(row)} · {indicator.geography}"
        value = indicator.headline.format(row[indicator.headline.column])
        unit = " index points" if not indicator.headline.unit else ""
        change = comparison_value(indicator, frame) if frame is not None else None
        comparison = Measure("", "", indicator.comparison_unit,
                             digits=0 if indicator.comparison_unit == "bp" else 1).format(change, signed=True)
        items.append((indicator.title, value, unit.strip(), period,
                      f"{comparison} {indicator.comparison}" if pd.notna(change) else ""))
    metric_grid(items)
    if daily_error:
        issues.append(daily_error)
    for issue in issues:
        st.warning(issue)

    section("Recent data")
    summary = []
    if data.get("cpi") is not None:
        cpi = data["cpi"].iloc[-1]
        gap = cpi["inflation_rate"] - CPI["target"]
        if abs(gap) < 0.00001:
            summary.append(f"In {cpi['date']:%B %Y}, annual CPI inflation matched the {CPI['target']:g}% target.")
        else:
            summary.append(f"In {cpi['date']:%B %Y}, annual CPI inflation was {abs(gap):.1f} percentage points "
                           f"{'above' if gap > 0 else 'below'} the {CPI['target']:g}% target.")
    for key, name in (("gdp", "Real GDP"), ("retail", "Retail volumes")):
        if data.get(key) is not None:
            row = data[key].iloc[-1]
            change = row["month_on_month_growth_pct"]
            if pd.notna(change):
                value = Measure("", "").format(change, signed=True)
                summary.append(f"{name} recorded {value} month-on-month growth in {row['date']:%B %Y}.")
    if summary:
        st.html(f'<div class="mp-summary">{escape(" ".join(summary))}</div>')

    section("Five-year view")
    for container, key in zip(st.columns(2), ("cpi", "gdp")):
        with container:
            if data.get(key) is not None:
                indicator = INDICATORS[key]
                plot_series(indicator, date_range(data[key], indicator.period_end, 5), indicator.headline, compact=True)


def render_indicator():
    heading("Economic indicators", "Explore each series by measure and reference period.")
    choice, view = st.columns(2)
    with choice:
        key = st.selectbox("Indicator", tuple(INDICATORS), format_func=lambda key: INDICATORS[key].title)
    indicator = INDICATORS[key]
    with view:
        selected = st.selectbox("Measure", indicator.measures, format_func=lambda item: item.label, key=f"measure-{key}")
    frame, issue = load_series(indicator)
    if frame is None:
        st.error(issue)
        return
    period = st.segmented_control("Date range", tuple(TIME_RANGES), default="5 years", key=f"range-{key}")
    visible = date_range(frame, indicator.period_end, TIME_RANGES[period or "5 years"])
    label = indicator.period_label(visible.iloc[-1])
    value = selected.format(visible.iloc[-1][selected.column])
    st.html(f'<div class="mp-summary"><strong>{escape(label)} · {escape(indicator.geography)}</strong>'
            f'{escape(selected.label)} <b>{escape(value)}</b></div>')
    plot_series(indicator, visible, selected)
    section("Selected period statistics")
    stats = range_statistics(visible, selected)
    metric_grid([(name, selected.format(value) if name != "Observations" else f"{value:,}", "", "", "")
                 for name, value in stats.items()], stats=True)
    st.download_button("Download selected period CSV", visible.to_csv(index=False),
                       file_name=f"{key}_selected_period.csv", mime="text/csv", on_click="ignore")
    if key == "bank":
        daily, problem = load_bank_daily()
        if daily is not None:
            st.download_button("Download original daily Bank Rate CSV", daily.to_csv(index=False),
                               file_name="uk_bank_rate_daily.csv", mime="text/csv", on_click="ignore")
        else:
            st.warning(problem)
    section("Source and limitations")
    st.markdown(f"{indicator.limitation} [Official source · {indicator.source['series_id']}]({indicator.source['source_page']})")


def readable_date(value):
    if not value:
        return "Unavailable"
    try:
        parsed = pd.Timestamp(value)
        if pd.isna(parsed):
            return "Unavailable"
        return parsed.strftime("%d %b %Y, %H:%M UTC" if parsed.tzinfo else "%d %b %Y")
    except (TypeError, ValueError):
        return "Unavailable"


def render_methodology():
    heading("Data and methodology", "Publication schedules, retrieval times and validation status for the saved exports.")
    st.markdown("This public dashboard reads a dated, read-only snapshot." if st.session_state.get("public_dashboard")
                else "Run `.venv/bin/python -m src.project_update update` to publish a new local snapshot.")
    st.caption("A scheduled date that has passed is a prompt to check the source.")
    today = datetime.now(ZoneInfo("Europe/London")).date()
    for indicator in INDICATORS.values():
        with st.expander(f"{indicator.title} · {indicator.source['series_id']}", expanded=True):
            frame, issue = load_series(indicator)
            meta, meta_issue = read_local(indicator.source["freshness_file"], cached_freshness)
            daily, daily_issue = load_bank_daily() if indicator.key == "bank" else (None, None)
            if issue or meta_issue or daily_issue:
                st.warning(" ".join(error for error in (issue, meta_issue, daily_issue) if error))
            latest = frame.iloc[-1] if frame is not None else None
            recorded = meta or {}
            fields = {
                "Publisher": indicator.source["publisher"],
                "Series": indicator.source["series_id"] + (" · IUMBEDR month-end check" if indicator.key == "bank" else ""),
                "Coverage": indicator.geography,
                "Frequency": indicator.source["frequency"],
                "Units": indicator.source["unit"],
                "Latest reference period": indicator.period_label(latest) if latest is not None else "Unavailable",
                "Publication or decision date": readable_date(recorded.get("release_date") or recorded.get("latest_decision_published")),
                "Next scheduled release or decision": readable_date(recorded.get("next_scheduled_release_date") or recorded.get("next_scheduled_decision")),
                "Retrieved (UTC)": readable_date(recorded.get("retrieved_at_utc")),
            }
            if daily is not None:
                fields["Latest daily Bank Rate date"] = f"{daily.iloc[-1]['date']:%d %b %Y}"
            field_html = "".join(f"<div><dt>{escape(k)}</dt><dd>{escape(v)}</dd></div>" for k, v in fields.items())
            st.html(f'<dl class="mp-source-grid">{field_html}</dl>')
            if meta is not None and latest is not None and freshness_matches(meta, indicator, latest, daily.iloc[-1] if daily is not None else None):
                if release_check_due(meta, today):
                    st.warning("A scheduled release or decision is due. Check the publisher or refresh the snapshot.")
                st.caption(f"Status at retrieval · {meta['status']}")
            elif meta is not None and latest is not None:
                st.warning("The saved freshness report does not match the exported observations. Refresh the snapshot before relying on this status.")
            links = f"[Official source]({indicator.source['source_page']})"
            if indicator.key == "bank":
                links += f" · [MPC decisions]({BANK_RATE['policy_url']}) · [CPI input]({CPI['source_page']})"
            if indicator.key == "wages":
                links += f" · [CPI input]({CPI_INDEX['source_page']})"
            st.markdown(f"{indicator.limitation} {links}")


def render_analysis():
    heading("Economic analysis", "Compare growth rates and changes across the six indicators.")
    frames, freshness = {}, {}
    for key, indicator in INDICATORS.items():
        frames[key], issue = load_series(indicator)
        if issue:
            st.warning(issue)
        meta, _ = read_local(indicator.source["freshness_file"], cached_freshness)
        freshness[key] = meta
    try:
        monthly = build_monthly_dataset(frames)
    except ValueError as error:
        st.error(str(error))
        return
    analysis_view.render(monthly, dataset_metadata(freshness))


def main(*, public=False):
    st.set_page_config(page_title="UK MacroPredict", layout="wide", initial_sidebar_state="collapsed")
    st.html(PROJECT_ROOT / "src" / "dashboard.css")
    folder, updated, issue = None, None, None
    st.session_state["public_dashboard"] = public
    try:
        if public:
            folder = PUBLIC_FOLDER
            updated = verify_manifest(folder, "public")["published_at_utc"]
        else:
            folder, updated = published_data()
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        if public:
            st.error("The public dashboard bundle is missing or could not be verified.")
            return
        issue = f"The published snapshot could not be located. Showing the saved local files. {error}"
    st.session_state["published_data_folder"] = folder
    label = "Economic data monitor"
    if updated:
        timestamp = datetime.fromisoformat(updated).astimezone(ZoneInfo("Europe/London"))
        label += f" · Updated {timestamp:%d %b %Y, %H:%M %Z}"
    st.html(f'<header class="mp-brand"><strong>UK MacroPredict</strong><span>{escape(label)}</span></header>')
    if issue:
        st.warning(issue)
    page = st.radio("Dashboard section", SECTIONS, horizontal=True, label_visibility="collapsed")
    st.html('<div class="mp-divider"></div>')
    if page == "Overview":
        render_overview()
    elif page == "Economic indicators":
        render_indicator()
    elif page == "Analysis":
        render_analysis()
    elif page == "Data and methodology":
        render_methodology()
    else:
        heading("Forecasts", "Experimental research forecasts for UK inflation and real GDP growth. The ONS publishes the observed data.")
        forecast_view.render(section, metric_grid, folder, public=public)


if __name__ == "__main__":
    main()
