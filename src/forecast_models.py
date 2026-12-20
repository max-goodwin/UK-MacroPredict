"""Fit and score the four shared forecast models."""

from dataclasses import dataclass, field

import numpy as np

MODEL_NAMES = ("persistence", "historical_mean", "autoregression", "ridge")
MODEL_LABELS = {
    "persistence": "Persistence",
    "historical_mean": "Historical mean",
    "autoregression": "Autoregression",
    "ridge": "Multivariate Ridge",
}
MIN_TRAINING_ROWS = 60


@dataclass
class ModelForecast:
    value: float
    training_observations: int
    intercept: float | None = None
    coefficients: dict = field(default_factory=dict)


def regression_forecast(training, current, features, alpha=0.0):
    """Fit a linear model with optional Ridge penalty, scaling from training rows only."""
    columns = [feature.name for feature in features]
    rows = training.dropna(subset=columns)
    if len(rows) < MIN_TRAINING_ROWS or current[columns].isna().any():
        return None

    x = rows[columns].to_numpy(dtype=float)
    y = rows["target"].to_numpy(dtype=float)
    # Centre and scale using the training sample. A constant feature gets scale 1.
    centre = x.mean(axis=0)
    scale = x.std(axis=0)
    scale[scale == 0] = 1
    design = (x - centre) / scale
    response = y - y.mean()
    if alpha:
        # Extra rows implement a penalty on slopes only: alpha × sum(slope²).
        design = np.vstack((design, np.sqrt(alpha) * np.eye(len(columns))))
        response = np.concatenate((response, np.zeros(len(columns))))
    scaled_slopes = np.linalg.lstsq(design, response, rcond=None)[0]
    slopes = scaled_slopes / scale
    intercept = float(y.mean() - centre @ slopes)
    prediction = float(intercept + current[columns].to_numpy(dtype=float) @ slopes)
    return ModelForecast(prediction, len(rows), intercept, dict(zip(columns, slopes.tolist())))


def predict_models(known_targets, training, current, ridge_alphas, spec):
    """Use each model's available training history and return eligible predictions."""
    if len(known_targets) < MIN_TRAINING_ROWS:
        return {}, {}
    forecasts = {
        "persistence": ModelForecast(float(known_targets.iloc[-1]), 1),
        "historical_mean": ModelForecast(float(known_targets.mean()), len(known_targets)),
        "autoregression": regression_forecast(training, current, spec.autoregressive_features),
    }
    ridge = {
        float(alpha): regression_forecast(training, current, spec.features, alpha=alpha)
        for alpha in ridge_alphas
    }
    return forecasts, ridge


def error_metrics(forecast, actual, persistence_mae):
    """Compute errors in percentage points and relative MAE improvement in percent."""
    errors = np.asarray(forecast, dtype=float) - np.asarray(actual, dtype=float)
    mae = float(np.abs(errors).mean())
    return {
        "n_forecasts": len(errors),
        "mae_pp": mae,
        "rmse_pp": float(np.sqrt(np.mean(errors ** 2))),
        "mean_forecast_error_pp": float(errors.mean()),
        "mae_improvement_vs_persistence_pct": (
            100 * (1 - mae / persistence_mae) if persistence_mae > 0 else None
        ),
    }
