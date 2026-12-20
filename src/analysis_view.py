"""Streamlit charts and controls for retrospective economic analysis."""

import json

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from .economic_analysis import (
    ANALYSIS_COLUMNS, MEASURES, METHODS, MIN_PAIRS,
    correlation_matrix, lagged_correlations, pair_correlation, paired_months, rolling_correlations,
)


BLUE = "#285B91"
COLOURS = [(0, "#637187"), (0.5, "#F4F6F9"), (1, BLUE)]
LABELS = {measure.column: measure for measure in MEASURES.values()}
# Abbreviations keep all six columns legible on a phone.
MATRIX_LABELS = ["CPI", "GDP", "Unemp.", "Pay", "Bank", "Retail"]


def show_chart(chart, key, description, height=350, *, showlegend=False):
    chart.update_layout(
        template="none", height=height, paper_bgcolor="#fbfcfd", plot_bgcolor="#fbfcfd",
        font={"family": "system-ui, sans-serif", "size": 12, "color": "#43566e"},
        margin={"l": 10, "r": 12, "t": 16, "b": 14}, showlegend=showlegend,
        hoverlabel={"bgcolor": "#ffffff", "bordercolor": "#b8c7d7", "font_color": "#17283f"},
    )
    chart.update_xaxes(automargin=True, gridcolor="#e2e8ef")
    chart.update_yaxes(automargin=True, gridcolor="#e2e8ef", zerolinecolor="#a5b4c6")
    st.plotly_chart(chart, width="stretch", theme=None, key=key, alt=description,
                    config={"displayModeBar": False, "responsive": True, "scrollZoom": False})


def chart_heading(text):
    st.html(f'<div class="mp-divider"></div><h2 class="mp-section">{text}</h2>')


def correlation_label(coefficient):
    return f"{coefficient:+.2f}" if pd.notna(coefficient) else "Unavailable"


def show_matrix(frame, method):
    coefficients, counts = correlation_matrix(frame, method)
    display = [[f"{value:.2f}" if pd.notna(value) else "—" for value in row]
               for row in coefficients.to_numpy()]
    details = [[f"{LABELS[y].label} × {LABELS[x].label}<br>"
                f"{method}: {correlation_label(coefficients.loc[y, x])}<br>Pairs: {counts.loc[y, x]}"
                for x in coefficients.columns] for y in coefficients.index]
    chart = go.Figure(go.Heatmap(
        x=MATRIX_LABELS, y=MATRIX_LABELS, z=coefficients.to_numpy(), zmin=-1, zmax=1,
        colorscale=COLOURS, colorbar={"title": "r"}, xgap=2, ygap=2,
        text=display, texttemplate="%{text}", hovertext=details, hovertemplate="%{hovertext}<extra></extra>",
        hoverongaps=False,
    ))
    chart.update_yaxes(autorange="reversed")
    chart.update_xaxes(side="bottom", tickangle=0)
    show_chart(chart, "analysis-matrix", f"{method} contemporaneous correlation matrix", height=385)
    with st.expander("Matrix values and sample sizes"):
        names = {column: LABELS[column].short_label for column in frame.columns}
        st.caption("Correlation (paired months). A dash marks an undefined coefficient.")
        table = coefficients.round(2).astype(object)
        for x in coefficients.index:
            for y in coefficients.columns:
                rating = coefficients.loc[x, y]
                table.loc[x, y] = f"{rating:+.2f} ({counts.loc[x, y]})" if pd.notna(rating) else f"— ({counts.loc[x, y]})"
        st.dataframe(table.rename(index=names, columns=names), width="stretch")


def show_scatter(pairs, x, y, lag, method):
    coefficient, n = pair_correlation(pairs, method)
    st.caption(f"{method} correlation {correlation_label(coefficient)} · {n} paired months")
    if pairs.empty:
        st.info("There are no paired observations for this period and lag.")
        return

    point_labels = [f"X: {earlier:%b %Y}<br>Y: {later:%b %Y}"
                    for earlier, later in zip(pairs["x_month"], pairs.index)]
    chart = go.Figure(go.Scatter(
        x=pairs["x"], y=pairs["y"], mode="markers", text=point_labels,
        marker={"color": BLUE, "opacity": 0.62, "size": 7},
        hovertemplate=f"%{{text}}<br>X: %{{x:.2f}} {x.unit}<br>Y: %{{y:.2f}} {y.unit}<extra></extra>",
    ))
    chart.update_xaxes(title=f"{x.short_label} ({x.unit})")
    chart.update_yaxes(title=f"{y.short_label} ({y.unit})")
    show_chart(chart, "analysis-scatter", f"Scatter plot of {x.label} and {y.label} at lag {lag}")


def correlation_trend(results, x, x_title, key, method):
    chart = go.Figure(go.Scatter(
        x=x, y=results["correlation"], customdata=results["pairs"], mode="lines+markers",
        line={"color": BLUE, "width": 2}, marker={"size": 4},
        hovertemplate="%{x}<br>Correlation %{y:+.2f}<br>Pairs %{customdata}<extra></extra>",
    ))
    chart.add_hline(y=0, line_color="#a5b4c6", line_width=1)
    chart.update_xaxes(title=x_title)
    chart.update_yaxes(title="Correlation", range=[-1.05, 1.05])
    show_chart(chart, key, f"{method} correlation by {x_title.lower()}")


def render(monthly, metadata):
    st.caption("Retrospective analysis · Uses the latest saved revisions. Historical release dates and archived vintages "
               "are required to reconstruct what was known at a forecast date.")
    if monthly.empty:
        st.info("Load at least one validated indicator export to start the analysis.")
        return

    start = monthly.index.min().start_time.date()
    end = monthly.index.max().start_time.date()
    default_start = max(start, (pd.Timestamp(end) - pd.DateOffset(years=10)).date())
    left, right = st.columns((2, 1))
    with left:
        selected = st.date_input("Reference month range", value=(default_start, end), min_value=start,
                                 max_value=monthly.index.max().end_time.date(), key="analysis-period")
    with right:
        method = st.selectbox("Correlation method", METHODS, key="analysis-method")
    if len(selected) != 2:
        st.info("Select the start and end of the reference month range.")
        return

    first, last = (pd.Period(day, freq="M") for day in selected)
    frame = monthly.loc[first:last, list(ANALYSIS_COLUMNS)]
    if frame.empty:
        st.info("No reference months fall within this range.")
        return

    chart_heading("Correlation matrix")
    st.caption(f"Same reference month · {first:%b %Y} to {last:%b %Y}. "
               "Pearson measures linear association. Spearman measures association in ranks.")
    show_matrix(frame, method)

    chart_heading("Compare two indicators")
    left, right = st.columns(2)
    format_label = lambda key: MEASURES[key].label
    keys = tuple(MEASURES)
    with left:
        x_key = st.selectbox("X · earlier series", keys, index=keys.index("bank"), format_func=format_label)
    with right:
        y_key = st.selectbox("Y · later series", keys, format_func=format_label)
    x, y = MEASURES[x_key], MEASURES[y_key]
    st.caption("At lag k, X in month t is paired with Y k calendar months later. Both months must fall inside the selected range.")
    lag = st.slider("Lag for scatter and rolling charts (months)", 0, 24, 0)
    pairs = paired_months(frame, x.column, y.column, lag)
    show_scatter(pairs, x, y, lag, method)

    chart_heading("Lagged correlations")
    lags = lagged_correlations(frame, x.column, y.column, method)
    correlation_trend(lags, list(lags.index), "Lag in months (X leads Y)", "analysis-lags", method)
    with st.expander("Lag coefficients and sample sizes"):
        st.dataframe(lags.round(3), width="stretch")

    chart_heading("Rolling correlation")
    window = st.selectbox("Trailing window (calendar months)", (12, 24, 36, 60), index=2)
    rolling = rolling_correlations(pairs, frame.index, window, method)
    st.caption(f"{window} trailing calendar months ending at Y's reference month · selected lag {lag}.")
    if rolling.empty:
        st.info("Choose a shorter rolling window or a longer reference period.")
    else:
        correlation_trend(rolling, rolling.index.to_timestamp(), "Window ending", "analysis-rolling", method)
        with st.expander("Rolling coefficients and sample sizes"):
            st.dataframe(rolling.round(3).rename(index=str), width="stretch")

    chart_heading("Interpretation and data")
    st.markdown(
        f"Correlation does not establish causation. Each result uses available pairs only and requires at least {MIN_PAIRS} "
        "pairs and variation in both measures. Counts are paired months. They do not measure statistical independence. "
        "Labour estimates, annual changes and rolling windows overlap. Autocorrelation and searching across many lags can make an association look stronger. "
        "Sources also differ in geography, publication delays and revisions. The analysis aligns reference months and does not simulate when figures were known."
    )
    with st.expander("Transformations and source coverage"):
        for key, measure in MEASURES.items():
            source = metadata["sources"][key]
            st.markdown(f"**{measure.label}.** {measure.transformation} "
                        f"{source['geography']} · {source['frequency']}. {source['publication_note']} "
                        f"[Official source · {source['series_id']}]({source['source_page']})")
    st.download_button("Download full monthly dataset", monthly.to_csv(), file_name="uk_macro_monthly_analysis.csv",
                       mime="text/csv", on_click="ignore")
    st.download_button("Download data dictionary and source metadata", json.dumps(metadata, indent=2),
                       file_name="uk_macro_monthly_metadata.json", mime="application/json", on_click="ignore")
