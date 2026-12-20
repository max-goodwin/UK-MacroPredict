"""Dashboard definitions and validation for the pipeline's local exports."""

from dataclasses import dataclass
from datetime import date
import json
from pathlib import Path

import pandas as pd

from .config import BANK_RATE, CPI, GDP, RETAIL, UNEMPLOYMENT, WAGES
from .observations import validate_periodic_data


@dataclass(frozen=True)
class Measure:
    column: str
    label: str
    unit: str = "%"
    digits: int = 1

    def format(self, value, signed=False):
        if pd.isna(value):
            return "Unavailable"
        value = round(float(value), self.digits) or 0.0
        sign = "+" if signed and value > 0 else ""
        suffix = self.unit if self.unit == "%" else f" {self.unit}" if self.unit else ""
        return f"{sign}{value:,.{self.digits}f}{suffix}"


@dataclass(frozen=True)
class Indicator:
    key: str
    title: str
    geography: str
    source: dict
    measures: tuple[Measure, ...]
    limitation: str
    comparison: str
    comparison_column: str | None = None
    comparison_unit: str = "pp"
    period_end: str = "date"
    rolling: bool = False

    @property
    def headline(self):
        return self.measures[0]

    def period_label(self, row):
        if self.rolling:
            start, end = row["window_start"], row["window_end"]
            if start.year == end.year:
                return f"{start:%b}–{end:%b %Y}"
            return f"{start:%b %Y}–{end:%b %Y}"
        if self.key == "bank":
            return f"{row['date']:%d %b %Y} month-end"
        return f"{row['date']:%B %Y}"


def index_measures(column, label):
    return (
        Measure(column, label, ""),
        Measure("month_on_month_growth_pct", "Month-on-month growth"),
        Measure("year_on_year_growth_pct", "Year-on-year growth"),
        Measure("three_month_on_previous_three_month_growth_pct", "Three months vs previous three"),
    )


INDICATORS = {
    "cpi": Indicator(
        "cpi", "CPI inflation", "United Kingdom", CPI,
        (Measure("inflation_rate", "Annual CPI inflation"),
         Measure("six_month_average", "Six-month average of annual CPI")),
        "All-items CPI measures a representative basket. It does not describe every household's costs. The series is an annual rate observed each month.",
        "vs previous month",
    ),
    "gdp": Indicator(
        "gdp", "Real GDP", "United Kingdom", GDP,
        index_measures("real_gdp_index", "Real GDP index"),
        "Seasonally adjusted chained-volume output index. Historical estimates can be revised. Growth from the rounded index can differ from the ONS headline. Rolling three-month growth compares adjacent windows.",
        "month on month", "month_on_month_growth_pct", "%",
    ),
    "unemployment": Indicator(
        "unemployment", "Unemployment", "United Kingdom", UNEMPLOYMENT,
        (Measure("unemployment_rate_pct", "Unemployment rate"),),
        "Seasonally adjusted rate for economically active people aged 16 and over. Estimates cover overlapping three-month windows and are subject to sampling uncertainty and reweighting. Changes use published rounded rates.",
        "vs previous three months", "unemployment_rate_change_vs_preceding_window_pp",
        period_end="window_end", rolling=True,
    ),
    "wages": Indicator(
        "wages", "Regular pay growth", "Great Britain", WAGES,
        (Measure("nominal_regular_pay_growth_pct", "Nominal regular pay growth"),
         Measure("estimated_real_regular_pay_growth_pct", "Estimated real regular pay growth")),
        "Seasonally adjusted annual earnings growth for overlapping three-month windows, excluding bonuses and arrears. The real-pay estimate matches UK CPI to both pay windows. Survey estimates and seasonal factors can be revised.",
        "vs previous three months", "nominal_regular_pay_growth_change_vs_preceding_window_pp",
        period_end="window_end", rolling=True,
    ),
    "bank": Indicator(
        "bank", "Bank Rate", "United Kingdom", BANK_RATE,
        (Measure("bank_rate_pct", "Month-end Bank Rate", "%", 2),
         Measure("backward_looking_real_bank_rate_pct", "Backward-looking real rate", "%", 2)),
        "The overview uses the last saved business-day observation. History uses verified completed month-ends. The real-rate estimate uses CPI published after month-end and is retrospective.",
        "at last month-end", "change_bp", "bp",
    ),
    "retail": Indicator(
        "retail", "Retail sales volumes", "Great Britain", RETAIL,
        index_measures("retail_sales_volume_index", "Retail sales volume index"),
        "Seasonally adjusted chain-volume series for all retailers including automotive fuel. The survey covers goods and uses four-, four- and five-week accounting periods. Values can be revised.",
        "month on month", "month_on_month_growth_pct", "%",
    ),
}


def read_indicator_csv(path, date_column, required, *, monthly=True):
    """Reject broken dates or values and retain legitimate blanks in derived columns."""
    frame = pd.read_csv(path)
    required_columns = {date_column, *required}
    if date_column == "window_end":
        required_columns.update({"window_start", "ons_reference_month"})
    missing = required_columns.difference(frame.columns)
    if missing:
        raise ValueError(f"Missing columns: {', '.join(sorted(missing))}.")
    if frame.empty:
        raise ValueError("The CSV contains no observations.")

    dates = {date_column} | ({"window_start", "window_end", "ons_reference_month", "source_observation_date"} & set(frame.columns))
    for column in dates:
        frame[column] = pd.to_datetime(frame[column], format="%Y-%m-%d", errors="coerce")
        if frame[column].isna().any():
            raise ValueError(f"Invalid date in {column}.")
    for column in required:
        source = frame[column]
        numeric = pd.to_numeric(source, errors="coerce")
        if (source.notna() & numeric.isna()).any() or numeric.isin([float("inf"), float("-inf")]).any():
            raise ValueError(f"Invalid number in {column}.")
        frame[column] = numeric
    if frame[required[0]].isna().any():
        raise ValueError(f"Missing observation in {required[0]}.")
    if monthly:
        validate_periodic_data(frame.rename(columns={date_column: "date"}), required[0], "M", "month")
    elif frame[date_column].duplicated().any():
        raise ValueError("Duplicate observation dates.")
    if {"window_start", "window_end"}.issubset(dates):
        start = frame["window_start"].dt.to_period("M")
        end = frame["window_end"].dt.to_period("M")
        reference = frame["ons_reference_month"].dt.to_period("M")
        if not ((start + 2 == end) & reference.between(start + 1, end)
                & frame["window_start"].dt.is_month_start & frame["window_end"].dt.is_month_end).all():
            raise ValueError("Invalid rolling three-month window.")
    if "source_observation_date" in dates and frame["source_observation_date"].gt(frame[date_column]).any():
        raise ValueError("A month-end row uses a later observation.")
    return frame.sort_values(date_column).reset_index(drop=True)


def read_freshness(path):
    metadata = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(metadata, dict) or not isinstance(metadata.get("status"), str) or not metadata["status"].strip():
        raise ValueError("The freshness report is missing its status.")
    stamp = pd.Timestamp(metadata.get("retrieved_at_utc"))
    if pd.isna(stamp) or stamp.tzinfo is None:
        raise ValueError("The freshness report has an invalid retrieval timestamp.")
    return metadata


def freshness_matches(metadata, indicator, latest, daily_latest=None):
    if indicator.key == "bank":
        return (metadata.get("daily_series_id") == indicator.source["series_id"]
                and metadata.get("latest_verified_month_end") == latest["date"].strftime("%Y-%m-%d")
                and daily_latest is not None
                and metadata.get("latest_daily_observation") == daily_latest["date"].strftime("%Y-%m-%d")
                and metadata.get("latest_daily_bank_rate_pct") == daily_latest["bank_rate_pct"])
    return (metadata.get("series_id") == indicator.source["series_id"]
            and metadata.get("latest_observation_date") == latest["ons_reference_month" if indicator.rolling else "date"].strftime("%Y-%m-%d")
            and (not indicator.rolling or all(metadata.get(f"latest_{column}") == latest[column].strftime("%Y-%m-%d")
                                              for column in ("window_start", "window_end"))))


def release_check_due(metadata, today: date):
    scheduled = metadata.get("next_scheduled_release_date") or metadata.get("next_scheduled_decision")
    try:
        return bool(scheduled and date.fromisoformat(scheduled) <= today)
    except (ValueError, TypeError):
        return False


def date_range(frame, date_column, years):
    if years is None:
        return frame
    cutoff = frame[date_column].max() - pd.DateOffset(years=years)
    return frame.loc[frame[date_column] >= cutoff]


def comparison_value(indicator, frame):
    if indicator.comparison_column:
        return frame.iloc[-1][indicator.comparison_column]
    if len(frame) < 2:
        return None
    return frame[indicator.headline.column].iloc[-1] - frame[indicator.headline.column].iloc[-2]


def range_statistics(frame, measure):
    values = frame[measure.column].dropna()
    return {"Observations": len(values), "Mean": values.mean(), "Median": values.median(),
            "Minimum": values.min(), "Maximum": values.max()}
