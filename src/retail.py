"""Collect and analyse seasonally adjusted Great Britain retail sales volumes."""

import json

import matplotlib.pyplot as plt
import requests

if __package__:
    from .collection import collect_ons_series
    from .config import RETAIL
    from .series_stats import ANNUAL_GROWTH, MONTHLY_GROWTH, ROLLING_GROWTH, analyse_index_growth
else:
    from collection import collect_ons_series
    from config import RETAIL
    from series_stats import ANNUAL_GROWTH, MONTHLY_GROWTH, ROLLING_GROWTH, analyse_index_growth


INDEX_COLUMN = RETAIL["value_column"]


def analyse_retail_sales(df):
    if df[INDEX_COLUMN].le(0).any():
        raise ValueError("Retail sales volumes must be positive to calculate growth.")
    return analyse_index_growth(df, INDEX_COLUMN)


def create_chart(df):
    fig, (index_ax, growth_ax) = plt.subplots(2, 1, figsize=(12, 7), sharex=True, layout="constrained")
    fig.suptitle("Great Britain retail sales volumes", x=0.06, ha="left", fontsize=22, fontweight="bold")
    index_ax.set_title("All retailers including automotive fuel, seasonally adjusted", loc="left", fontsize=12)
    index_ax.plot(df["date"], df[INDEX_COLUMN], color="#174873", linewidth=1.8)
    index_ax.set_ylabel(RETAIL["unit"])
    growth_ax.set_title("Growth compared with the same period a year earlier", loc="left", fontsize=12)
    growth_ax.axhline(0, color="#687786", linewidth=0.9)
    growth_ax.plot(df["date"], df[ANNUAL_GROWTH], color="#08776B", linewidth=1.5)
    growth_ax.set_ylabel("Growth (%)")
    growth_ax.set_xlabel("Source: Office for National Statistics, Retail Sales Index (J5EK)", loc="left", labelpad=12)
    for ax in (index_ax, growth_ax):
        ax.grid(axis="y", color="#DCE4EB")
        ax.set_axisbelow(True)
        ax.spines[["top", "right", "left"]].set_visible(False)
    path = RETAIL["chart_file"]
    path.parent.mkdir(exist_ok=True)
    fig.savefig(path, dpi=240)
    plt.close(fig)


def main():
    try:
        cleaned, freshness = collect_ons_series(RETAIL)
        analysed = analyse_retail_sales(cleaned)
        RETAIL["data_file"].parent.mkdir(exist_ok=True)
        cleaned.to_csv(RETAIL["data_file"], index=False)
        analysed.to_csv(RETAIL["analysis_file"], index=False)
        RETAIL["freshness_file"].write_text(json.dumps(freshness, indent=2) + "\n", encoding="utf-8")
        create_chart(analysed)
    except (requests.RequestException, ValueError, KeyError, OSError) as error:
        print(f"Retail sales pipeline error: {error}")
        return 1

    latest = analysed.iloc[-1]
    print(f"Retail sales: {len(cleaned)} periods from {cleaned['date'].iloc[0]:%B %Y} to {latest['date']:%B %Y}.")
    print(f"Latest volume index ({RETAIL['unit']}): {latest[INDEX_COLUMN]:.1f}")
    print(f"Month-on-month: {latest[MONTHLY_GROWTH]:+.1f}% | Year-on-year: {latest[ANNUAL_GROWTH]:+.1f}%")
    print(f"Latest three months vs preceding three months: {latest[ROLLING_GROWTH]:+.1f}%")
    print(f"ONS release: {freshness['release_date']} | Next release: {freshness['next_scheduled_release_date']}")
    print(f"Freshness: {freshness['status']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
