CREATE TABLE IF NOT EXISTS forecast_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    sources_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS forecasts (
    id INTEGER PRIMARY KEY,
    snapshot_id TEXT NOT NULL REFERENCES forecast_snapshots(snapshot_id),
    indicator TEXT NOT NULL CHECK (indicator IN ('cpi', 'gdp')),
    origin_date TEXT NOT NULL,
    target_month TEXT NOT NULL,
    horizon_months INTEGER NOT NULL CHECK (horizon_months IN (1, 3, 6, 12)),
    model TEXT NOT NULL,
    model_version TEXT NOT NULL,
    forecast_pct REAL NOT NULL,
    selected_on_validation INTEGER NOT NULL CHECK (selected_on_validation IN (0, 1)),
    latest_observation_month TEXT NOT NULL,
    latest_observation_pct REAL NOT NULL,
    generation_at_utc TEXT,
    archived_at_utc TEXT NOT NULL,
    provenance TEXT NOT NULL CHECK (provenance IN ('live_generation', 'legacy_import')),
    forward_verified INTEGER NOT NULL CHECK (forward_verified IN (0, 1)),
    point_export_sha256 TEXT NOT NULL,
    metadata_sha256 TEXT NOT NULL,
    input_sha256_json TEXT,
    UNIQUE (indicator, origin_date, horizon_months, model, model_version, snapshot_id)
);
CREATE INDEX IF NOT EXISTS forecasts_by_target ON forecasts(indicator, target_month);

CREATE TABLE IF NOT EXISTS prediction_intervals (
    forecast_id INTEGER NOT NULL REFERENCES forecasts(id),
    method TEXT NOT NULL CHECK (method IN ('fixed', 'expanding', 'rolling_36m', 'rolling_60m')),
    nominal_level_pct INTEGER NOT NULL CHECK (nominal_level_pct IN (80, 95)),
    lower_pct REAL NOT NULL,
    upper_pct REAL NOT NULL CHECK (upper_pct >= lower_pct),
    calibration_n INTEGER NOT NULL CHECK (calibration_n > 0),
    archived_at_utc TEXT NOT NULL,
    forward_verified INTEGER NOT NULL CHECK (forward_verified IN (0, 1)),
    PRIMARY KEY (forecast_id, method, nominal_level_pct)
);

CREATE TABLE IF NOT EXISTS ons_snapshots (
    id INTEGER PRIMARY KEY,
    indicator TEXT NOT NULL CHECK (indicator IN ('cpi', 'gdp')),
    series_id TEXT NOT NULL,
    retrieved_at_utc TEXT NOT NULL,
    recorded_at_utc TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    freshness_json TEXT NOT NULL,
    UNIQUE (indicator, retrieved_at_utc)
);

CREATE TABLE IF NOT EXISTS outcomes (
    id INTEGER PRIMARY KEY,
    snapshot_id INTEGER NOT NULL REFERENCES ons_snapshots(id),
    indicator TEXT NOT NULL CHECK (indicator IN ('cpi', 'gdp')),
    target_month TEXT NOT NULL,
    actual_pct REAL NOT NULL,
    UNIQUE (snapshot_id, indicator, target_month)
);
CREATE INDEX IF NOT EXISTS outcomes_by_target ON outcomes(indicator, target_month, id);
