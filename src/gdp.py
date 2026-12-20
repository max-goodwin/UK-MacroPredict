"""Collect and analyse the ONS monthly real GDP index."""

from datetime import datetime, timezone
import json

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import requests

if __package__:
    from .collection import download_json
    from .config import GDP
    from .observations import prepare_ons_series
    from .series_stats import ANNUAL_GROWTH, MONTHLY_GROWTH, ROLLING_GROWTH, ROLLING_INDEX, analyse_index_growth, describe_series
else:
    from collection import download_json
    from config import GDP
    from observations import prepare_ons_series
    from series_stats import ANNUAL_GROWTH, MONTHLY_GROWTH, ROLLING_GROWTH, ROLLING_INDEX, analyse_index_growth, describe_series


INDEX_COLUMN = GDP["value_column"]
GROWTH_LABELS = (
    (MONTHLY_GROWTH, "Month-on-month growth"),
    (ANNUAL_GROWTH, "Year-on-year growth"),
    (ROLLING_GROWTH, "Latest three months vs preceding three months"),
)


def clean_gdp_data(data):
    """Check the source and retain the full monthly ECY2 series."""
    return prepare_ons_series(data, GDP, datetime.now(timezone.utc))[0]


def calculate_gdp_growth(df):
    """Calculate growth from a validated, consecutive monthly index."""
    return analyse_index_growth(df, INDEX_COLUMN)


def display_gdp_summary(df, freshness):
    latest = df.iloc[-1]
    print(f"Validated {len(df)} monthly observations from {df['date'].iloc[0]:%B %Y} to {latest['date']:%B %Y}.")
    print("Missing months: 0. Duplicate months: 0.")
    print(f"Real GDP index ({latest['date']:%B %Y}, {GDP['unit']}): {latest[INDEX_COLUMN]:.1f}")
    print(f"Latest three-month average: {latest[ROLLING_INDEX]:.1f} index points")
    for column, label in GROWTH_LABELS:
        print(f"{label}: {latest[column]:+.1f}%")

    print("\nHistorical growth statistics calculated from the published index")
    for column, label in GROWTH_LABELS:
        history = df.dropna(subset=[column])
        stats = describe_series(history, column)
        highest_dates = ", ".join(stats["highest_dates"].dt.strftime("%b %Y"))
        lowest_dates = ", ".join(stats["lowest_dates"].dt.strftime("%b %Y"))
        print(f"{label} ({len(history)} observations)")
        print(f"  Mean {stats['mean']:.2f}%, median {stats['median']:.2f}%, "
              f"sample standard deviation {stats['sample_std']:.2f} percentage points")
        print(f"  Highest {stats['highest']:+.2f}% ({highest_dates}), "
              f"lowest {stats['lowest']:+.2f}% ({lowest_dates})")

    print(f"\nRetrieved at (UTC): {freshness['retrieved_at_utc']}")
    print(f"ONS release date: {freshness['release_date'] or 'unavailable'}")
    print(f"Next scheduled ONS release: {freshness['next_scheduled_release_date'] or 'unavailable'}")
    print(f"Freshness: {freshness['status']}")


def create_gdp_chart(df, path):
    fig, (level_ax, growth_ax) = plt.subplots(
        2, 1, figsize=(12, 7), sharex=True, layout="constrained",
        height_ratios=[1.4, 1],
    )
    fig.suptitle("UK monthly real GDP", x=0.06, ha="left", fontsize=23, fontweight="bold")
    level_ax.set_title("Seasonally adjusted chained-volume index", loc="left", fontsize=12)
    level_ax.plot(df["date"], df[INDEX_COLUMN], color="#174873", linewidth=2)
    level_ax.set_ylabel(GDP["unit"])
    latest = df.iloc[-1]
    level_ax.scatter(latest["date"], latest[INDEX_COLUMN], color="#174873", s=24, zorder=3)
    level_ax.annotate(
        f"{latest['date']:%b %Y}  |  {latest[INDEX_COLUMN]:.1f}",
        (latest["date"], latest[INDEX_COLUMN]), xytext=(-10, 7),
        textcoords="offset points", ha="right", color="#174873", fontsize=10,
    )

    growth_ax.set_title("Growth compared with the same month a year earlier", loc="left", fontsize=12)
    growth_ax.axhline(0, color="#607080", linewidth=0.9)
    growth_ax.plot(df["date"], df[ANNUAL_GROWTH], color="#08776B", linewidth=1.5)
    growth_ax.set_ylabel("Growth (%)")
    growth_ax.xaxis.set_major_locator(mdates.YearLocator(5))
    growth_ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
    growth_ax.set_xlabel("Source: Office for National Statistics, MGDP (ECY2)", loc="left", labelpad=12)

    for ax in (level_ax, growth_ax):
        ax.grid(axis="y", color="#DCE4EB", linewidth=0.8)
        ax.set_axisbelow(True)
        ax.spines[["top", "right", "left"]].set_visible(False)
        ax.spines["bottom"].set_color("#CCD6DF")
        ax.tick_params(length=0, pad=6)
    path.parent.mkdir(exist_ok=True)
    fig.savefig(path, dpi=240)
    plt.close(fig)


def main():
    try:
        print("Connecting to ONS monthly GDP (ECY2)...")
        data = download_json(GDP["source_url"])
        retrieved_at = datetime.now(timezone.utc)
        cleaned, freshness = prepare_ons_series(data, GDP, retrieved_at)

        analysed = calculate_gdp_growth(cleaned)
        GDP["data_file"].parent.mkdir(exist_ok=True)
        cleaned.to_csv(GDP["data_file"], index=False)
        analysed.to_csv(GDP["analysis_file"], index=False)
        GDP["freshness_file"].write_text(json.dumps(freshness, indent=2) + "\n", encoding="utf-8")
        create_gdp_chart(analysed, GDP["chart_file"])
    except (requests.exceptions.RequestException, ValueError, KeyError, OSError) as error:
        print(f"GDP pipeline error: {error}")
        return 1

    display_gdp_summary(analysed, freshness)
    for output in ("data_file", "analysis_file", "freshness_file", "chart_file"):
        print(f"Saved {GDP[output]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
