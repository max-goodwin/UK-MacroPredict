"""Interactive research forecasts from the saved CPI, GDP and interval exports."""

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from .analysis_view import BLUE, show_chart
from .config import CPI, DATA_FOLDER, GDP as GDP_SOURCE
from .forecast_engine import HORIZONS
from .forecast_intervals import INTERVAL_LEVELS
from .forecast_models import MODEL_LABELS, MODEL_NAMES
from . import forecast_track_view
from .forecast_uncertainty import METHOD_LABELS, METHODS
from .forecast_view_data import INDICATORS, ORIGIN_KEYS, forecast_status, pick_interval, read_snapshot, snapshot_paths


NAVY = "#17283F"
BAND = "rgba(40, 91, 145, 0.16)"
SOURCE = {"cpi": CPI, "gdp": GDP_SOURCE}
VALIDATION = "validation_selection"
MODEL_COLUMNS = {
    "model": "Model", "mae_pp": "MAE (pp)", "rmse_pp": "RMSE (pp)",
    "mean_forecast_error_pp": "Mean error (pp)", "mae_improvement_vs_persistence_pct": "vs persistence (%)",
    "n_forecasts": "Forecasts",
}
INTERVAL_COLUMNS = {
    "method": "Method", "coverage_pct": "Empirical (%)", "average_width_pp": "Mean width (pp)",
    "mean_interval_score_pp": "Interval score (pp)", "n_forecasts": "Forecasts",
}


@st.cache_data(show_spinner=False, max_entries=6)
def cached_snapshot(indicator, paths, revisions):
    return read_snapshot(indicator, paths)


def load_snapshot(indicator, folder=None):
    paths = snapshot_paths(indicator, folder) if folder is not None else snapshot_paths(indicator)
    revisions = []
    for path in paths.values():
        info = path.stat()
        revisions.append((path.name, info.st_mtime_ns, info.st_size))
    return cached_snapshot(indicator, paths, tuple(revisions))


def month_label(value):
    return pd.Period(value, freq="M").strftime("%b %Y")


def download(label, frame, name):
    st.download_button(label, frame.to_csv(index=False).encode("utf-8"),
                       file_name=name, mime="text/csv", on_click="ignore", key=name)


def add_observed(chart, x, y):
    chart.add_scatter(x=x, y=y, mode="lines", name="Observed", line={"color": NAVY, "width": 2.2},
                      connectgaps=False,
                      hovertemplate="%{x|%b %Y}<br>Observed %{y:.2f}%<extra></extra>")


def setup_figure(chart, axis):
    chart.update_layout(
        xaxis={"type": "date", "tickformat": "%b %y", "title": "Reference month", "showgrid": False},
        yaxis={"title": axis},
        legend={"orientation": "h", "x": 0, "y": 1.01, "xanchor": "left", "yanchor": "bottom"},
        hovermode="closest",
    )


def outlook_figure(snapshot, outlook, horizon, level, axis):
    chart = go.Figure()
    lookback = pd.Timestamp(snapshot.latest_month) - pd.DateOffset(years=3)
    history = snapshot.history.loc[snapshot.history["date"].ge(lookback)]
    targets = pd.to_datetime(outlook["target_month"], format="%Y-%m")
    add_observed(chart, history["date"], history["actual_pct"])
    for target, row in zip(targets, outlook.itertuples()):
        if pd.notna(row.lower_pct):
            # A discrete patch at each target leaves the unforecast months empty.
            chart.add_shape(type="rect", x0=target - pd.Timedelta(days=7), x1=target + pd.Timedelta(days=7),
                            y0=row.lower_pct, y1=row.upper_pct, fillcolor=BAND, line_width=0, layer="below")
    active = outlook["horizon_months"].eq(horizon)
    hover = [
        f"{MODEL_LABELS[row.model]}<br>{level}% interval {row.lower_pct:.2f}% to {row.upper_pct:.2f}%"
        if pd.notna(row.lower_pct) else f"{MODEL_LABELS[row.model]}<br>Interval unavailable"
        for row in outlook.itertuples()
    ]
    chart.add_scatter(
        x=targets, y=outlook["forecast_pct"], mode="markers", name="Experimental forecast",
        marker={"color": BLUE, "size": [11 if value else 8 for value in active],
                "symbol": ["diamond" if value else "circle" for value in active]},
        text=hover, hovertemplate="%{x|%b %Y}<br>Forecast %{y:.2f}%<br>%{text}<extra></extra>",
    )
    chart.add_vline(x=snapshot.origin, line_dash="dot", line_color="#8c9cb1", line_width=1)
    setup_figure(chart, axis)
    # Shapes depict per-horizon uncertainty; include their outer bounds in the axis.
    values = pd.concat([history["actual_pct"], outlook["forecast_pct"], outlook["lower_pct"], outlook["upper_pct"]])
    low, high = values.min(), values.max()
    pad = max(0.2, (high - low) * 0.06)
    chart.update_yaxes(range=[low - pad, high + pad])
    return chart


def historical_figure(backtest, intervals, level, model, axis):
    rows = backtest.merge(intervals[[*ORIGIN_KEYS, "lower_pct", "upper_pct"]], how="left",
                          on=ORIGIN_KEYS, validate="one_to_one")
    rows.index = pd.PeriodIndex(rows["target_month"], freq="M")
    rows = rows.reindex(pd.period_range(rows.index.min(), rows.index.max(), freq="M"))
    dates = rows.index.to_timestamp()
    chart = go.Figure()
    if rows["lower_pct"].notna().any():
        # Separate runs of available intervals so a missing month creates a visible gap.
        available = rows["lower_pct"].notna()
        runs = available.ne(available.shift()).cumsum()
        for index, (_, band) in enumerate(rows.loc[available].groupby(runs)):
            x = band.index.to_timestamp()
            chart.add_scatter(x=x, y=band["lower_pct"], mode="lines", line_width=0,
                              showlegend=False, hoverinfo="skip")
            chart.add_scatter(x=x, y=band["upper_pct"], mode="lines", line_width=0, fill="tonexty",
                              fillcolor=BAND, name=f"{level}% interval", showlegend=index == 0,
                              hoverinfo="skip")
    add_observed(chart, dates, rows["actual_pct"])
    chart.add_scatter(x=dates, y=rows["forecast_pct"], mode="lines", name=MODEL_LABELS[model],
                      line={"color": BLUE, "width": 2}, connectgaps=False,
                      hovertemplate="%{x|%b %Y}<br>Forecast %{y:.2f}%<extra></extra>")
    setup_figure(chart, axis)
    return chart


def show_outlook(snapshot, outlook, horizon, level, spec, grid):
    release = (f"ONS release {snapshot.latest_release:%d %b %Y}" if snapshot.latest_release is not None
               else "Release date unavailable in saved metadata")
    tiles = [("Latest observed", f"{snapshot.latest_value:.2f}", "%", month_label(snapshot.latest_month), release)]
    for row in outlook.itertuples():
        interval = (f"{level}% interval  {row.lower_pct:.2f}% to {row.upper_pct:.2f}%"
                    if pd.notna(row.lower_pct) else "Interval unavailable")
        tiles.append((f"{row.horizon_months}-month forecast", f"{row.forecast_pct:.2f}", "%",
                      f"{month_label(row.target_month)} · {MODEL_LABELS[row.model]}", interval))
    grid(tiles, stats=True)
    chart = outlook_figure(snapshot, outlook, horizon, level, spec.chart_unit)
    show_chart(chart, "forecast-outlook-chart", f"{spec.title} and four separate future forecasts",
               height=366, showlegend=True)
    st.caption("The dotted line marks the forecast origin. Shading applies only to the four target months. "
               "The diamond marks the selected horizon.")
    download("Download forecast outlook CSV", outlook, f"{spec.file_prefix}_dashboard_outlook.csv")


def show_performance(snapshot, selected, horizon, level, method, spec):
    performance = snapshot.performance.loc[snapshot.performance["horizon_months"].eq(horizon)]
    row = performance.loc[performance["model"].eq(selected)].iloc[0]
    st.caption(f"{MODEL_LABELS[selected]} · {horizon}-month horizon · {int(row['n_forecasts'])} evaluated forecasts")
    table = performance[list(MODEL_COLUMNS)].copy()
    table["model"] = table["model"].map(MODEL_LABELS)
    st.dataframe(table.rename(columns=MODEL_COLUMNS).round(2), hide_index=True, width="stretch")
    st.caption("Errors are in percentage points (pp). Positive mean error indicates overprediction. "
               "Positive improvement indicates a lower MAE than persistence.")
    backtest = snapshot.backtest.loc[snapshot.backtest["horizon_months"].eq(horizon) &
                                     snapshot.backtest["model"].eq(selected)]
    intervals = pick_interval(snapshot.replay, method, level)
    plot = historical_figure(backtest, intervals, level, selected, spec.chart_unit)
    show_chart(plot, "forecast-backtest-chart", f"{horizon}-month historical forecasts and outcomes",
               height=352, showlegend=True)
    st.caption("Historical forecasts are dated by target month. Shading uses the selected interval method "
               "on the previously evaluated final period.")
    left, right = st.columns(2)
    with left:
        download("Download model comparison CSV", performance, f"{spec.file_prefix}_{horizon}m_performance.csv")
    with right:
        interval_fields = ["lower_pct", "upper_pct", "covered", "interval_score_pp", "calibration_n"]
        rows = backtest.merge(intervals[[*ORIGIN_KEYS, *interval_fields]], on=ORIGIN_KEYS, how="left").assign(
            interval_method=method, nominal_level_pct=level
        )
        name = f"{spec.file_prefix}_{horizon}m_{selected}_{method}_{level}_history.csv"
        download("Download historical forecast CSV", rows, name)


def show_uncertainty(snapshot, selected, horizon, level, method, prefix):
    rows = snapshot.uncertainty.loc[snapshot.uncertainty["model"].eq(selected) &
                                    snapshot.uncertainty["horizon_months"].eq(horizon) &
                                    snapshot.uncertainty["nominal_level_pct"].eq(level)]
    active = rows.loc[rows["method"].eq(method)]
    if active.empty:
        st.info("Coverage for this calibration is unavailable in the saved comparison.")
    else:
        coverage = active["coverage_pct"].item()
        st.markdown(f"**{level}% nominal · {coverage:.1f}% observed coverage** "
                    f"for {METHOD_LABELS[method].lower()} in this replay.")
    table = rows.set_index("method").reindex(METHODS).rename_axis("method").reset_index()
    table["method"] = table["method"].map(METHOD_LABELS)
    st.dataframe(table[list(INTERVAL_COLUMNS)].rename(columns=INTERVAL_COLUMNS).round(2),
                 hide_index=True, width="stretch")
    st.caption("Exploratory comparison using the previously examined final evaluation period and matching origins. "
               "Coverage falls below the nominal level for many combinations. Lower interval scores favour "
               "narrower intervals while penalising misses.")
    download("Download interval comparison CSV", rows, f"{prefix}_{horizon}m_{selected}_{level}_intervals.csv")


def show_methodology(indicator):
    source = SOURCE[indicator]
    st.markdown(
        "**Point models.** Persistence carries forward the latest available value. The historical mean averages "
        "earlier released values. Autoregression learns from the target’s own lags. Multivariate Ridge adds "
        "lagged economic indicators and shrinks their coefficients."
    )
    st.markdown(
        "**Timing and evaluation.** Training expands chronologically, with scaling fitted on training rows. "
        "Each horizon is fitted separately. An earlier validation window selected the models. "
        "CPI usually arrives the following month, while GDP is given a two-month historical release allowance. "
        "Historical data can be revised. Incomplete release calendars and vintages limit the backtest."
    )
    st.markdown(
        "**Intervals.** The fixed method uses pre-final validation errors. Expanding adds all eligible past "
        "errors. Rolling methods use the most recent 36 or 60 calendar months. Only outcomes released by each "
        "origin can contribute. Shocks and changes in the economy can make later errors very different, "
        "so future coverage is uncertain."
    )
    target = ("Annual all-items CPI inflation for the UK."
              if indicator == "cpi" else
              "Annual growth from the seasonally adjusted monthly real GDP output index, compared with the same month a year earlier.")
    st.markdown(f"{target} [ONS source · {source['series_id']}]({source['source_page']})")


def render(section, grid, folder=None, *, public=False):
    indicator = st.selectbox("Economic indicator", tuple(INDICATORS), format_func=lambda key: INDICATORS[key].title,
                             key="forecast-indicator")
    spec = INDICATORS[indicator]
    track_options = {"public_folder": folder} if public else {}
    try:
        status = forecast_status(folder or DATA_FOLDER)
        if status["state"] != "current":
            facts = status["indicators"][indicator]
            month = facts["latest_eligible_month"]
            message = f"No new forecast for {status['attempted_origin']}. Required releases are pending."
            if month is not None:
                message += f" The latest eligible observation was {facts['latest_eligible_value_pct']:.2f}% for {month}."
            if status["state"] == "older_forecast":
                message += f" Showing the earlier forecast with origin {status['saved_origins'][indicator]}."
            st.warning(message)
            missing = set(facts["missing_features"])
            source_labels = {"cpi": "CPI", "gdp": "GDP", "unemployment": "unemployment",
                             "wages": "regular pay", "bank": "Bank Rate", "retail": "retail sales"}
            pending = sorted({source_labels[feature.source] for feature in spec.features if feature.name in missing})
            if pending:
                st.caption("Required forecast inputs still unavailable at the cutoff · " + ", ".join(pending))
            if status["state"] == "unavailable":
                section("Forecast Track Record")
                forecast_track_view.render(indicator, 1, "autoregression", "expanding", 80, download, **track_options)
                return
        snapshot = load_snapshot(indicator, folder) if folder is not None else load_snapshot(indicator)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        st.error(f"The saved {spec.title} forecasts could not be loaded." + ("" if public else f" {error}"))
        if not public:
            st.caption("Regenerate the full forecast snapshot with `.venv/bin/python -m src.project_update update`.")
        section("Forecast Track Record")
        forecast_track_view.render(indicator, 1, "autoregression", "expanding", 80, download, **track_options)
        return

    left, middle, right = st.columns((1, 1.5, 1.5))
    with left:
        horizon = st.selectbox("Forecast horizon", HORIZONS, format_func=lambda value: f"{value} months"
                               if value != 1 else "1 month", key="forecast-horizon")
    default_model = snapshot.model_at(horizon)
    with middle:
        model = st.selectbox(
            "Forecasting model", (VALIDATION, *MODEL_NAMES),
            format_func=lambda choice: (f"Validation pick · {MODEL_LABELS[default_model]}"
                                        if choice == VALIDATION else MODEL_LABELS[choice]),
            key="forecast-model",
        )
    with right:
        method = st.selectbox("Interval method", tuple(METHODS), index=tuple(METHODS).index("expanding"),
                              format_func=METHOD_LABELS.__getitem__, key="forecast-interval-method")
    level = st.radio("Prediction interval level", INTERVAL_LEVELS, format_func=lambda value: f"{value}%",
                     horizontal=True, key="forecast-level")
    selected = default_model if model == VALIDATION else model

    section("Forecast outlook")
    st.caption(f"Saved forecast origin {snapshot.origin:%d %b %Y} · {METHOD_LABELS[method]} calibration")
    if snapshot.generated_at is not None:
        st.caption(f"Generated {snapshot.generated_at.tz_convert('UTC'):%d %b %Y, %H:%M UTC}")
    st.caption("Expanding calibration is a provisional default. Its exploratory performance varies by horizon.")
    outlook = snapshot.outlook(None if model == VALIDATION else model, method, level)
    show_outlook(snapshot, outlook, horizon, level, spec, grid)

    section("Model performance")
    show_performance(snapshot, selected, horizon, level, method, spec)

    section("Forecast uncertainty")
    show_uncertainty(snapshot, selected, horizon, level, method, spec.file_prefix)

    section("Forecast Track Record")
    forecast_track_view.render(indicator, horizon, selected, method, level, download, **track_options)

    section("Forecast methodology")
    with st.expander("Models, publication timing and uncertainty"):
        show_methodology(indicator)
