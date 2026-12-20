"""Prepare and validate tables of dated economic observations."""

import math
from zoneinfo import ZoneInfo

import pandas as pd

if __package__:
    from .freshness import ons_freshness_report, parse_release_date
else:
    from freshness import ons_freshness_report, parse_release_date


# ECY2 publishes a blank unit field. Its official title supplies the index,
# seasonal adjustment and chained-volume definition.
ONS_DEFINITIONS = {
    "D7G7": ("CPI ANNUAL RATE 00: ALL ITEMS 2015=100", "%", -100, None),
    "ECY2": ("Gross Value Added - Monthly (Index 1dp) :CVM SA", "", 0, None),
    "MGSX": ("Unemployment rate (aged 16 and over, seasonally adjusted): %", "%", -1, 100),
    "KAI9": ("AWE: Whole Economy Year on Year Three Month Average Growth (%): Seasonally Adjusted Regular Pay Excluding Arrears", "%", -100, None),
    "D7BT": ("CPI INDEX 00: ALL ITEMS 2015=100", "Index, base year = 100", 0, None),
    "J5EK": ("RSI:Volume Seasonally Adjusted:All Retailers inc fuel:All Business Index", "Index, base year = 100", 0, None),
}


def prepare_ons_series(payload, indicator, retrieved_at):
    """Check the requested ONS series, its monthly coverage and freshness."""
    if not isinstance(payload, dict):
        raise ValueError("Expected an ONS series object.")
    description = payload.get("description")
    identifier = indicator["series_id"]
    if not isinstance(description, dict) or (
        description.get("cdid") != identifier
        or description.get("datasetId") != indicator["dataset_id"]
    ):
        raise ValueError(f"Expected ONS series {identifier} in dataset {indicator['dataset_id']}.")
    title, unit, lower, upper = ONS_DEFINITIONS[identifier]
    normalise = lambda text: " ".join(str(text).casefold().split())
    if (normalise(description.get("title")) != normalise(title)
            or normalise(description.get("unit")) != normalise(unit)
            or description.get("preUnit", "") != ""):
        raise ValueError(f"{identifier} has an unexpected ONS title or unit.")

    column = indicator["value_column"]
    df = clean_ons_monthly_data(payload, column)
    validate_periodic_data(df, column, indicator["period_frequency"], "month", indicator["name"])
    if (not df["date"].dt.is_month_start.all() or df[column].le(lower).any()
            or (upper is not None and (df[column].lt(0).any() or df[column].gt(upper).any()))):
        raise ValueError(f"{identifier} has invalid monthly dates or economic values.")
    if any(row.get("sourceDataset", indicator["dataset_id"]) != indicator["dataset_id"]
           for row in payload["months"]):
        raise ValueError(f"{identifier} contains observations from an unexpected dataset.")
    if df["date"].iloc[0].strftime("%Y-%m") > indicator["first_published_month"]:
        raise ValueError(f"{identifier} is missing its known history from {indicator['first_published_month']}.")

    freshness = ons_freshness_report(indicator, df["date"].iloc[-1], retrieved_at, description)
    advertised = freshness["advertised_latest_period"]
    if advertised != freshness["latest_observation_period"]:
        raise ValueError(f"{identifier} does not match the latest reference month advertised by ONS.")
    if "number" in description:
        try:
            agrees = math.isclose(float(description["number"]), float(df[column].iloc[-1]), abs_tol=1e-9)
        except (TypeError, ValueError):
            agrees = False
        if not agrees:
            raise ValueError(f"{identifier} disagrees with the latest value advertised by ONS.")
    for field in ("releaseDate", "nextRelease"):
        value = description.get(field)
        if value and str(value).casefold() not in ("to be announced", "tba") and parse_release_date(value) is None:
            raise ValueError(f"{identifier} has an invalid {field}.")
    if "inconsistent" in freshness["status"].lower():
        raise ValueError(f"{identifier} has inconsistent publication dates.")
    period = df["date"].iloc[-1].to_period("M") + indicator.get("end_month_offset", 0)
    release = parse_release_date(description.get("releaseDate"))
    retrieved_day = retrieved_at.astimezone(ZoneInfo(indicator["release_timezone"])).date()
    if period.end_time.date() > (release or retrieved_day) or (release and release > retrieved_day):
        raise ValueError(f"{identifier} has observations outside its publication window.")
    return df, freshness


def clean_ons_monthly_data(data, value_column):
    """Convert the monthly rows in an ONS time-series response into a table."""
    observations = data.get("months", [])
    if not isinstance(observations, list) or not observations or not all(isinstance(row, dict) for row in observations):
        raise ValueError(
            "No monthly observations returned. "
            f"API response keys: {list(data.keys())}"
        )

    df = pd.DataFrame(observations)
    if {"year", "month"}.issubset(df.columns):
        month_labels = df["year"].astype(str) + " " + df["month"].astype(str)
        full_dates = pd.to_datetime(month_labels, format="%Y %B", errors="coerce")
        short_dates = pd.to_datetime(month_labels, format="%Y %b", errors="coerce")
        df["date"] = full_dates.fillna(short_dates)
    elif "date" not in df.columns:
        raise ValueError("The API did not return date information.")

    df = df.rename(columns={"value": value_column})
    return clean_observations(df, value_column)


def clean_observations(df, value_column):
    """Keep dates and values, convert their types and sort oldest first."""
    df = df[["date", value_column]].copy()
    df["date"] = pd.to_datetime(df["date"], format="mixed", errors="coerce")
    df[value_column] = pd.to_numeric(df[value_column], errors="coerce")
    return df.sort_values("date").reset_index(drop=True)


def validate_periodic_data(df, value_column, frequency, period_name, value_name="value"):
    """Require one finite observation in each period from start to end."""
    if df.empty:
        raise ValueError("No observations found.")

    values = df[value_column]
    invalid_values = values.isna() | values.isin([float("inf"), float("-inf")])
    invalid_rows = (df["date"].isna() | invalid_values).sum()
    if invalid_rows:
        raise ValueError(f"Invalid date or {value_name} in {invalid_rows} row(s).")

    periods = pd.PeriodIndex(df["date"], freq=frequency)
    duplicates = periods[periods.duplicated()].unique()
    expected = pd.period_range(periods.min(), periods.max(), freq=frequency)
    missing = expected.difference(periods)
    if len(duplicates) or len(missing):
        duplicate_labels = ", ".join(str(period) for period in duplicates) or "none"
        missing_labels = ", ".join(str(period) for period in missing) or "none"
        raise ValueError(
            f"Duplicate {period_name}s: {duplicate_labels}. "
            f"Missing {period_name}s: {missing_labels}."
        )
