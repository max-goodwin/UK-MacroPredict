"""Build a retrospective monthly dataset and calculate descriptive correlations."""

from dataclasses import dataclass
from itertools import combinations_with_replacement
import json

import pandas as pd

from .config import DATA_FOLDER
from .dashboard_data import INDICATORS, read_freshness, read_indicator_csv


@dataclass(frozen=True)
class AnalysisMeasure:
    column: str
    label: str
    short_label: str
    unit: str
    transformation: str
    publication_note: str


MEASURES = {
    "cpi": AnalysisMeasure("cpi_inflation_yoy_pct", "CPI inflation (annual)", "CPI inflation", "%",
                           "Published year-on-year CPI inflation.",
                           "Monthly CPI is generally released during the following month."),
    "gdp": AnalysisMeasure("gdp_growth_yoy_pct", "Real GDP growth (annual)", "GDP growth", "%",
                           "100 × (monthly real GDP index / index 12 months earlier − 1).",
                           "Monthly GDP is released after the reference month and revised as source data and methods change."),
    "unemployment": AnalysisMeasure("unemployment_change_yoy_pp", "Unemployment rate change (annual)", "Unemployment change", "pp",
                                    "Rate minus the rate for the rolling window ending 12 months earlier.",
                                    "Published after the three-month window closes. Survey reweighting and new vintages can revise history."),
    "wages": AnalysisMeasure("pay_growth_yoy_pct", "Regular pay growth (annual)", "Pay growth", "%",
                              "Published year-on-year nominal growth for a rolling three-month window.",
                              "Published after the window closes. Late responses and seasonal updates can revise estimates."),
    "bank": AnalysisMeasure("bank_rate_change_yoy_pp", "Bank Rate change (annual)", "Bank Rate change", "pp",
                             "Verified month-end rate minus the month-end rate 12 months earlier.",
                             "Decisions are announced on MPC dates or as needed. The export uses completed month-ends confirmed against IUMBEDR."),
    "retail": AnalysisMeasure("retail_growth_yoy_pct", "Retail volume growth (annual)", "Retail growth", "%",
                               "100 × (monthly retail volume index / index 12 months earlier − 1).",
                               "Published after the retail reporting period. Figures can be revised or rebased."),
}
ANALYSIS_COLUMNS = tuple(measure.column for measure in MEASURES.values())
METHODS = ("Pearson", "Spearman")
MIN_PAIRS = 3
DATASET_PATH = DATA_FOLDER / "uk_macro_monthly_analysis.csv"
METADATA_PATH = DATA_FOLDER / "uk_macro_monthly_metadata.json"


def build_monthly_dataset(frames):
    """Outer-align all indicators by calendar month, without filling missing observations."""
    pieces = []
    for key, frame in frames.items():
        if frame is None or frame.empty:
            continue
        indicator = INDICATORS[key]
        dates = frame[indicator.period_end]
        months = pd.PeriodIndex(dates, freq="M", name="reference_month")
        if months.hasnans or months.has_duplicates:
            raise ValueError(f"{indicator.title} has invalid or duplicate reference months.")

        value = indicator.headline.column
        original_date = "ons_reference_month" if indicator.rolling else "date"
        columns = {original_date: f"{key}_observation_date"}
        if indicator.rolling:
            columns.update(window_start=f"{key}_window_start", window_end=f"{key}_window_end")
        if key == "bank":
            columns["source_observation_date"] = "bank_source_observation_date"
        piece = frame[[*columns, value]].rename(columns=columns).copy()
        piece.index = months
        pieces.append(piece)

    if not pieces:
        return pd.DataFrame(columns=ANALYSIS_COLUMNS, index=pd.PeriodIndex([], freq="M", name="reference_month"))
    combined = pd.concat(pieces, axis=1).sort_index()
    months = pd.period_range(combined.index.min(), combined.index.max(), freq="M", name="reference_month")
    combined = combined.reindex(months)

    for key, measure in MEASURES.items():
        value = INDICATORS[key].headline.column
        values = combined[value] if value in combined else pd.Series(float("nan"), index=months)
        if key in ("gdp", "retail"):
            if values.le(0).any():
                raise ValueError(f"{INDICATORS[key].title} index values must be positive.")
            values = (values / values.shift(12) - 1) * 100
        elif key in ("unemployment", "bank"):
            values = values - values.shift(12)
        combined[measure.column] = values
    return combined


def dataset_metadata(freshness_by_key):
    """Describe the exported columns and retain snapshot-level source metadata."""
    sources = {}
    for key, indicator in INDICATORS.items():
        measure = MEASURES[key]
        source = indicator.source
        sources[key] = {
            "series_id": source["series_id"], "publisher": source["publisher"],
            "dataset_id": source.get("dataset_id"), "source_url": source["source_url"],
            "source_page": source["source_page"], "geography": indicator.geography,
            "frequency": source["frequency"], "source_unit": source["unit"],
            "input_export": source["analysis_file"].name,
            "source_value_column": indicator.headline.column,
            "observation_date_column": f"{key}_observation_date",
            "reference_month_rule": (
                "Month containing the end of the published three-month window" if indicator.rolling
                else "Month containing the verified month-end" if key == "bank"
                else "Calendar month of the source reference label"
            ),
            "extra_date_columns": (
                [f"{key}_window_start", f"{key}_window_end"] if indicator.rolling
                else ["bank_source_observation_date"] if key == "bank" else []
            ),
            "analysis_column": measure.column, "analysis_unit": measure.unit,
            "transformation": measure.transformation, "publication_note": measure.publication_note,
            "source_limitations": indicator.limitation,
            "saved_freshness_report": freshness_by_key.get(key),
        }
    return {
        "dataset_type": "Retrospective analysis of saved exports",
        "reference_month_format": "YYYY-MM",
        "point_in_time_available": False,
        "availability_note": "Reference months and retrieval timestamps do not identify when historical values first became available. Historical release calendars and archived data vintages are required for point-in-time analysis.",
        "sources": sources,
    }


def paired_months(frame, x, y, lag=0):
    """Pair X in month t with Y in month t+lag, within the selected range."""
    if not 0 <= lag <= 24:
        raise ValueError("Lag must be between 0 and 24 months.")
    # Index by Y's month so every rolling window is dated at the later observation.
    x_months = frame.index - lag
    pairs = pd.DataFrame({"x": frame[x].reindex(x_months).to_numpy(),
                          "y": frame[y].to_numpy(), "x_month": x_months}, index=frame.index)
    return pairs.dropna(subset=["x", "y"])


def pair_correlation(pairs, method):
    """Calculate Pearson or Pearson on pairwise average ranks, with tie handling."""
    if method not in METHODS:
        raise ValueError(f"Unknown correlation method: {method}")
    valid = pairs[["x", "y"]].dropna()
    n = len(valid)
    if n < MIN_PAIRS or valid["x"].nunique() < 2 or valid["y"].nunique() < 2:
        return float("nan"), n
    if method == "Spearman":
        valid = valid.rank(method="average")
    coefficient = valid["x"].corr(valid["y"])
    return float(max(-1, min(1, coefficient))) if pd.notna(coefficient) else float("nan"), n


def correlation_matrix(frame, method):
    """Return a symmetric coefficient matrix and corresponding pair counts."""
    columns = frame.columns
    correlations = pd.DataFrame(float("nan"), index=columns, columns=columns)
    counts = pd.DataFrame(0, index=columns, columns=columns)
    for x, y in combinations_with_replacement(columns, 2):
        coefficient, n = pair_correlation(paired_months(frame, x, y), method)
        correlations.loc[x, y] = correlations.loc[y, x] = coefficient
        counts.loc[x, y] = counts.loc[y, x] = n
    return correlations, counts


def lagged_correlations(frame, x, y, method):
    results = [pair_correlation(paired_months(frame, x, y, lag), method) for lag in range(25)]
    return pd.DataFrame(results, index=pd.RangeIndex(25, name="lag_months"), columns=["correlation", "pairs"])


def rolling_correlations(pairs, months, window, method):
    """Use trailing calendar windows and show the usable pair count for each."""
    if window < MIN_PAIRS:
        raise ValueError(f"The rolling window must be at least {MIN_PAIRS} months.")
    results = []
    # A window requires the full calendar span, although some pairs can be missing.
    for end in months[window - 1:]:
        start = end - window + 1
        coefficient, n = pair_correlation(pairs.loc[start:end], method)
        results.append((end, coefficient, n))
    return pd.DataFrame(results, columns=["month", "correlation", "pairs"]).set_index("month")


def main():
    frames, freshness = {}, {}
    for key, indicator in INDICATORS.items():
        source = indicator.source
        frames[key] = read_indicator_csv(source["analysis_file"], indicator.period_end, (indicator.headline.column,))
        try:
            freshness[key] = read_freshness(source["freshness_file"])
        except (OSError, TypeError, ValueError) as error:
            print(f"Freshness metadata unavailable for {indicator.title}: {error}")
    monthly = build_monthly_dataset(frames)
    monthly.to_csv(DATASET_PATH)
    METADATA_PATH.write_text(json.dumps(dataset_metadata(freshness), indent=2) + "\n", encoding="utf-8")
    print(f"Saved {len(monthly)} months ({monthly.index.min()} to {monthly.index.max()}) to {DATASET_PATH}.")
    print(f"Saved the data dictionary and source metadata to {METADATA_PATH}.")


if __name__ == "__main__":
    main()
