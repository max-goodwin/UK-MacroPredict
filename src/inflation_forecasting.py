"""Command-line entry point for UK annual CPI inflation forecasting."""

from .forecast_data import INFLATION
from .forecast_engine import forecast_cli


if __name__ == "__main__":
    forecast_cli(INFLATION)
