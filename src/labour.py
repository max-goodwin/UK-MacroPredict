"""Download ONS unemployment and pay growth and estimate CPI-adjusted pay growth."""

from datetime import datetime, timezone
import json

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import pandas as pd
import requests

if __package__:
    from .collection import download_json
    from .config import CPI_INDEX, UNEMPLOYMENT, WAGES
    from .observations import prepare_ons_series as prepare_series
    from .series_stats import add_moving_averages, describe_series
else:
    from collection import download_json
    from config import CPI_INDEX, UNEMPLOYMENT, WAGES
    from observations import prepare_ons_series as prepare_series
    from series_stats import add_moving_averages, describe_series


WINDOW_MONTHS = 3
MONTHS_PER_YEAR = 12
REAL_GROWTH = "estimated_real_regular_pay_growth_pct"
MATCHED_CPI_GROWTH = "matched_three_month_cpi_inflation_pct"


def add_labour_windows(df, end_month_offset):
    """Keep the ONS reference month and make the actual window explicit."""
    month = df["date"].dt.to_period("M")
    window_end = month + end_month_offset
    window_start = window_end - (WINDOW_MONTHS - 1)
    result = df.rename(columns={"date": "ons_reference_month"})
    result.insert(1, "window_start", window_start.dt.to_timestamp())
    result.insert(2, "window_end", window_end.dt.to_timestamp(how="end").dt.normalize())
    return result


def add_wage_adjustment(wages, cpi):
    """Match CPI to both three-month windows used by the published pay growth rate."""
    cpi_column = CPI_INDEX["value_column"]
    if cpi[cpi_column].le(0).any():
        raise ValueError("CPI index values must be positive for real pay calculations.")

    # A monthly index makes the year-ago lookup exact even if a CPI month is missing.
    prices = cpi.set_index("date").asfreq("MS")
    add_moving_averages(prices, cpi_column, [(WINDOW_MONTHS, "window_cpi")])
    prices.index = prices.index.to_period("M")
    window_end = wages["window_end"].dt.to_period("M")

    result = wages.copy()
    result["cpi_index_window_average"] = window_end.map(prices["window_cpi"])
    result["cpi_index_year_earlier_window_average"] = (window_end - MONTHS_PER_YEAR).map(prices["window_cpi"])
    price_ratio = result["cpi_index_window_average"] / result["cpi_index_year_earlier_window_average"]
    result[MATCHED_CPI_GROWTH] = (price_ratio - 1) * 100
    nominal_ratio = 1 + result[WAGES["value_column"]] / 100
    result[REAL_GROWTH] = (nominal_ratio / price_ratio - 1) * 100
    return result


def add_changes(df, columns):
    """Compare rate levels across non-overlapping periods, in percentage points."""
    result = df.copy()
    for column in columns:
        label = column.removesuffix("_pct")
        result[f"{label}_change_vs_preceding_window_pp"] = df[column].diff(WINDOW_MONTHS)
        result[f"{label}_change_vs_year_earlier_pp"] = df[column].diff(MONTHS_PER_YEAR)
    return result


def create_chart(df, path, title, ylabel, lines):
    fig, ax = plt.subplots(figsize=(12, 5.6), layout="constrained")
    ax.set_title(title, loc="left", fontsize=21, fontweight="bold", pad=16)
    ax.set_ylabel(ylabel)
    ax.set_xlabel("Source: Office for National Statistics  |  Rolling three-month windows", loc="left", labelpad=13)
    for column, label, color in lines:
        ax.plot(df["window_end"], df[column], label=label, color=color,
                linestyle="--" if column == REAL_GROWTH else "-", linewidth=2)
    if len(lines) > 1:
        ax.axhline(0, color="#606E7C", linewidth=1)
        ax.legend(loc="upper left", frameon=True, edgecolor="#DCE4EB", facecolor="white")
    ax.xaxis.set_major_locator(mdates.YearLocator(5))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
    ax.grid(axis="y", color="#DCE4EB")
    ax.set_axisbelow(True)
    ax.spines[["top", "right", "left"]].set_visible(False)
    ax.spines["bottom"].set_color("#CCD6DF")
    ax.tick_params(length=0, pad=6)
    path.parent.mkdir(exist_ok=True)
    fig.savefig(path, dpi=240)
    plt.close(fig)


def save_results(indicator, cleaned, analysed, freshness, title, ylabel, lines):
    latest = analysed.iloc[-1]
    freshness["latest_window_start"] = latest["window_start"].date().isoformat()
    freshness["latest_window_end"] = latest["window_end"].date().isoformat()
    indicator["data_file"].parent.mkdir(exist_ok=True)
    cleaned.to_csv(indicator["data_file"], index=False)
    analysed.to_csv(indicator["analysis_file"], index=False)
    indicator["freshness_file"].write_text(json.dumps(freshness, indent=2) + "\n", encoding="utf-8")
    create_chart(analysed, indicator["chart_file"], title, ylabel, lines)

    print(f"\n{title} | {len(analysed)} rolling windows")
    print(f"Coverage: {analysed['window_start'].iloc[0]:%b %Y} to {latest['window_end']:%b %Y}")
    print(f"Latest window: {latest['window_start']:%b %Y} to {latest['window_end']:%b %Y}")
    print("Historical statistics describe overlapping estimates.")
    for column, label, _ in lines:
        history = analysed.dropna(subset=[column])
        base = column.removesuffix("_pct")
        latest_value = latest[column]
        previous_change = latest[f"{base}_change_vs_preceding_window_pp"]
        annual_change = latest[f"{base}_change_vs_year_earlier_pp"]
        latest_label = f"{latest_value:.1f}%" if pd.notna(latest_value) else "unavailable"
        print(f"{label}: {latest_label}")
        if not history.empty:
            stats = describe_series(history, column, date_column="window_end")
            print(f"  Historical mean {stats['mean']:.2f}%, median {stats['median']:.2f}%, "
                  f"sample standard deviation {stats['sample_std']:.2f} percentage points")
        for comparison, value in (("preceding non-overlapping window", previous_change), ("year-earlier window", annual_change)):
            change = f"{value:+.2f} percentage points" if pd.notna(value) else "unavailable"
            print(f"  Change vs {comparison}: {change}")

    print(f"Retrieved at (UTC): {freshness['retrieved_at_utc']}")
    print(f"ONS release: {freshness['release_date'] or 'unavailable'}; "
          f"next scheduled release: {freshness['next_scheduled_release_date'] or 'unavailable'}")
    print(f"Freshness: {freshness['status']}")


def collect(indicator):
    payload = download_json(indicator["source_url"])
    return prepare_series(payload, indicator, datetime.now(timezone.utc))


def run_unemployment():
    df, freshness = collect(UNEMPLOYMENT)
    unemployment = add_labour_windows(df, UNEMPLOYMENT["end_month_offset"])
    rate = UNEMPLOYMENT["value_column"]
    save_results(UNEMPLOYMENT, unemployment, add_changes(unemployment, [rate]), freshness,
                 "UK unemployment rate", "Economically active people aged 16+ (%)",
                 [(rate, "Unemployment rate", "#174873")])


def run_wages():
    df, freshness = collect(WAGES)
    wages = add_labour_windows(df, WAGES["end_month_offset"])
    cpi, cpi_freshness = collect(CPI_INDEX)
    adjusted = add_wage_adjustment(wages, cpi)
    analysed = add_changes(adjusted, [WAGES["value_column"], REAL_GROWTH])
    freshness["cpi_input"] = cpi_freshness
    matched = analysed.loc[analysed[REAL_GROWTH].notna(), "window_end"]
    freshness["latest_real_pay_window_end"] = matched.iloc[-1].date().isoformat() if not matched.empty else None
    save_results(WAGES, wages, analysed, freshness, "Great Britain regular pay growth", "Annual growth (%)",
                 [(WAGES["value_column"], "Nominal regular pay", "#174873"),
                  (REAL_GROWTH, "CPI-adjusted estimate", "#08776B")])


def main():
    try:
        run_unemployment()
        run_wages()
    except (requests.exceptions.RequestException, ValueError, KeyError, OSError) as error:
        print(f"Labour pipeline error: {error}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
