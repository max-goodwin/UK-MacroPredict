"""Read-only forecast archive view for Streamlit."""

import sqlite3

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from .analysis_view import BLUE, show_chart
from .forecast_archive import ARCHIVE_PATH, connect, outcome_history, track_metrics, track_records
from .forecast_models import MODEL_LABELS
from .forecast_uncertainty import METHOD_LABELS


def read_public_track(folder, indicator, horizon, model, method, level):
    records = pd.read_csv(folder / "forecast_track_record.csv")
    targets = records.loc[(records["indicator"] == indicator) & (records["horizon_months"] == horizon)
                          & (records["model"] == model) & (records["selection_method"] == method)
                          & (records["selection_level"] == level)]
    outcomes = pd.read_csv(folder / "forecast_outcomes.csv")
    return (targets.astype(object).where(targets.notna(), None).to_dict("records"),
            outcomes.loc[outcomes["indicator"].eq(indicator)].to_dict("records"))


def render(indicator, horizon, model, method, level, download, *, public_folder=None):
    if public_folder is None and not ARCHIVE_PATH.is_file():
        st.info("The local forecast archive has not been created. See README.md for the December import command.")
        return
    try:
        if public_folder is not None:
            rows, revisions = read_public_track(public_folder, indicator, horizon, model, method, level)
        else:
            with connect(ARCHIVE_PATH) as connection:
                rows = track_records(connection, indicator, horizon, model, method, level)
                revisions = outcome_history(connection, indicator)
    except (sqlite3.Error, OSError, ValueError, KeyError):
        st.warning("The forecast track record is unavailable.")
        return

    st.caption(f"{MODEL_LABELS[model]} · {horizon}-month horizon · {METHOD_LABELS[method]}, {level}%")
    st.caption("This track record uses archived predictions and later ONS observations. "
               "Scores use the first outcome seen in a local download. Its initial publication vintage is unverified.")
    if not rows:
        st.info("No archived predictions match this indicator, horizon and model yet.")
        return
    frame = pd.DataFrame(rows)
    pending = int(frame["status"].eq("Pending").sum())
    evaluated = len(frame) - pending
    st.markdown(f"**{pending} pending · {evaluated} matched**")
    metrics = track_metrics(rows)
    if metrics["n_forecasts"]:
        stats = pd.DataFrame([{
            "Scored forecasts": metrics["n_forecasts"], "MAE (pp)": metrics["mae_pp"],
            "RMSE (pp)": metrics["rmse_pp"], "Bias (pp)": metrics["bias_pp"],
            "Scored intervals": metrics["n_intervals"], "Coverage (%)": metrics["coverage_pct"],
        }])
        st.dataframe(stats.round(2), hide_index=True, width="stretch")
        scored = frame.loc[frame["forward_verified"].eq(1) & frame["error_pp"].notna()]
        target = pd.to_datetime(scored["target_month"], format="%Y-%m")
        chart = go.Figure(go.Scatter(
            x=target, y=scored["error_pp"], mode="markers", customdata=scored["origin_date"],
            marker={"color": BLUE, "size": 8},
            hovertemplate="%{x|%b %Y}<br>Origin %{customdata}<br>Error %{y:+.2f} pp<extra></extra>",
        ))
        chart.add_hline(y=0, line_color="#a5b4c6", line_width=1)
        chart.update_xaxes(title="Target month", tickformat="%b %Y")
        chart.update_yaxes(title="Forecast error (pp)")
        show_chart(chart, "forecast-track-errors", "Recorded forecast errors against first-observed ONS values")
    else:
        st.info("There are no scored forward forecasts for this selection yet.")

    fields = {
        "origin_date": "Origin", "target_month": "Target", "forecast_pct": "Forecast (%)",
        "lower_pct": "Lower (%)", "upper_pct": "Upper (%)", "first_observed_pct": "First observed (%)",
        "latest_observed_pct": "Latest observed (%)", "error_pp": "Error (pp)", "status": "Status",
    }
    st.dataframe(frame[list(fields)].rename(columns=fields).round(2), hide_index=True, width="stretch")
    st.caption("Scores require proof that the prediction was archived before its target month began. "
               "Coverage also requires that the selected bounds were archived before that month. "
               "The CSV includes generation and archive timestamps, model version and snapshot ID.")
    if frame["provenance"].eq("legacy_import").any():
        st.caption("The December 2026 import retains its original cutoff. The original generation time was unrecorded.")
    download("Download track record CSV", frame, f"{indicator}_{horizon}m_{model}_{method}_{level}_track_record.csv")
    if revisions:
        with st.expander("Observed outcomes and revisions"):
            history = pd.DataFrame(revisions)
            st.dataframe(history, hide_index=True, width="stretch")
            download("Download outcome history CSV", history, f"{indicator}_outcome_history.csv")
