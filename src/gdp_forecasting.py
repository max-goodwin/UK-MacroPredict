"""Command-line entry point for UK annual real GDP growth forecasting."""

from .forecast_data import GDP
from .forecast_engine import forecast_cli


if __name__ == "__main__":
    forecast_cli(GDP)
