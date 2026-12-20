"""Align the saved economic observations to explicit forecast cutoffs."""

from dataclasses import dataclass
import json

import numpy as np
import pandas as pd

from .economic_analysis import DATASET_PATH, MEASURES, METADATA_PATH


# Number of months from the reference month to the assumed availability month.
# The assumed availability day is the last day of that month.
RELEASE_DELAYS = {"cpi": 1, "gdp": 2, "unemployment": 2, "wages": 2, "bank": 0, "retail": 1}


@dataclass(frozen=True)
class Feature:
    name: str
    source: str
    lag: int  # Reference month is this many calendar months before the forecast origin.


CPI_FEATURES = tuple(Feature(f"cpi_lag_{lag}", "cpi", lag) for lag in (1, 2, 3, 6, 12))
GDP_FEATURES = tuple(Feature(f"gdp_growth_lag_{lag}", "gdp", lag) for lag in (2, 3, 4, 6, 12))
OTHER_INDICATORS = (
    Feature("unemployment_change_lag_2", "unemployment", 2),
    Feature("regular_pay_growth_lag_2", "wages", 2),
    Feature("bank_rate_change_lag_1", "bank", 1),
    Feature("retail_growth_lag_1", "retail", 1),
)
FEATURES = CPI_FEATURES + (GDP_FEATURES[0],) + OTHER_INDICATORS


@dataclass(frozen=True)
class ForecastSpec:
    source: str
    file_prefix: str
    field: str
    title: str
    chart_unit: str
    observed_label: str
    autoregressive_features: tuple[Feature, ...]
    features: tuple[Feature, ...]


INFLATION = ForecastSpec(
    "cpi", "uk_inflation", "cpi", "UK annual CPI inflation", "Annual CPI inflation (%)",
    "Observed CPI", CPI_FEATURES, FEATURES,
)
GDP = ForecastSpec(
    "gdp", "uk_gdp", "gdp_growth", "UK annual real GDP growth", "Annual real GDP growth (%)",
    "Observed GDP growth", GDP_FEATURES, GDP_FEATURES + (CPI_FEATURES[0],) + OTHER_INDICATORS,
)


def month_ends(months):
    return months.to_timestamp(how="end").normalize()


def read_inputs(dataset_path=DATASET_PATH, metadata_path=METADATA_PATH):
    """Read the existing unified exports without downloading or revising them."""
    frame = pd.read_csv(dataset_path, dtype={"reference_month": str})
    required = {"reference_month", *(measure.column for measure in MEASURES.values())}
    missing = required - set(frame.columns)
    if missing:
        raise ValueError(f"Unified dataset is missing columns: {', '.join(sorted(missing))}")
    labels = frame.pop("reference_month")
    if not labels.str.fullmatch(r"\d{4}-(0[1-9]|1[0-2])").fillna(False).all():
        raise ValueError("Forecast input reference months must use YYYY-MM.")
    frame.index = pd.PeriodIndex(labels, freq="M", name="reference_month")
    if frame.empty or frame.index.has_duplicates:
        raise ValueError("Forecast input must have data and unique reference months.")
    frame = frame.sort_index().reindex(pd.period_range(frame.index.min(), frame.index.max(), freq="M"))
    for measure in MEASURES.values():
        values = pd.to_numeric(frame[measure.column], errors="raise")
        if np.isinf(values).any():
            raise ValueError(f"Non-finite values in {measure.column}.")
        frame[measure.column] = values
    with metadata_path.open(encoding="utf-8") as file:
        metadata = json.load(file)
    return frame, metadata


def published_release(source, latest, metadata):
    """Return the recorded ONS release date when it matches the latest saved reference."""
    report = metadata.get("sources", {}).get(source, {}).get("saved_freshness_report", {})
    # The unemployment source label is the middle month. The unified table uses window end.
    if source in ("unemployment", "wages"):
        reference = report.get("latest_window_end")
    else:
        reference = report.get("latest_observation_period")
    if source == "bank" or latest is None or not reference or not report.get("release_date"):
        return None
    if pd.Period(reference, freq="M") != latest:
        return None
    release = pd.Timestamp(report["release_date"]).normalize()
    if release < latest.end_time.normalize():
        raise ValueError(f"Recorded {source} release precedes its reference month end.")
    return release


@dataclass
class ForecastData:
    observations: pd.DataFrame
    available_on: pd.DataFrame
    confirmed_releases: dict
    spec: ForecastSpec

    @classmethod
    def from_observations(cls, observations, metadata, spec=INFLATION):
        available_on = pd.DataFrame(index=observations.index)
        confirmed = {}
        for source, delay in RELEASE_DELAYS.items():
            values = observations[MEASURES[source].column]
            dates = pd.Series(month_ends(values.index + delay), index=values.index).where(values.notna())
            latest = values.last_valid_index()
            release = published_release(source, latest, metadata)
            if release is not None:
                dates.loc[latest] = release
                confirmed[source] = {"reference_month": str(latest), "release_date": str(release.date())}
            available_on[source] = dates
        return cls(observations, available_on, confirmed, spec)

    @property
    def target(self):
        return self.observations[MEASURES[self.spec.source].column]

    @property
    def target_releases(self):
        return self.available_on[self.spec.source]

    def known_targets(self, cutoff):
        """All saved target observations eligible to train a model on this date."""
        return self.target.loc[self.target_releases <= cutoff]

    def features_at(self, origins):
        """Build each feature using only values available by that row's own origin date."""
        origins = pd.DatetimeIndex(origins)
        origin_months = origins.to_period("M")
        matrix = pd.DataFrame(index=origins)
        for feature in self.spec.features:
            references = origin_months - feature.lag
            values = self.observations[MEASURES[feature.source].column].reindex(references)
            releases = self.available_on[feature.source].reindex(references)
            matrix[feature.name] = values.where(releases.to_numpy() <= origins.to_numpy()).to_numpy()
        return matrix

    def supervised_rows(self, historical_features, horizon, cutoff):
        """Pair past feature rows with targets published by the current fitting cutoff."""
        target_months = historical_features.index.to_period("M") + horizon
        targets = self.target.reindex(target_months)
        releases = self.target_releases.reindex(target_months)
        known = (historical_features.index < cutoff) & (releases.to_numpy() <= cutoff.to_datetime64())
        rows = historical_features.copy()
        rows["target"] = targets.to_numpy()
        return rows.loc[known].dropna(subset=["target"])
