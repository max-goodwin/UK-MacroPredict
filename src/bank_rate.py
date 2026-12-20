"""Preserve daily official Bank Rate and derive validated month-end rates."""

from datetime import datetime, timezone
from io import StringIO
import json
from zoneinfo import ZoneInfo

import matplotlib.pyplot as plt
import pandas as pd
import requests

if __package__:
    from .collection import collect_ons_series, download_text
    from .config import BANK_RATE, CPI
    from .freshness import bank_policy_metadata, bank_rate_freshness
    from .observations import validate_periodic_data
else:
    from collection import collect_ons_series, download_text
    from config import BANK_RATE, CPI
    from freshness import bank_policy_metadata, bank_rate_freshness
    from observations import validate_periodic_data


RATE = BANK_RATE["value_column"]
REAL_RATE = "backward_looking_real_bank_rate_pct"
USER_AGENT = {"User-Agent": "Mozilla/5.0 (compatible; UK MacroPredict research project)"}


def download_boe_series(series_id):
    return download_text(BANK_RATE["source_url"], params={
        "csv.x": "yes", "Datefrom": "01/Jan/1975", "Dateto": "now", "SeriesCodes": series_id,
        "CSVF": "TN", "UsingCodes": "Y", "VPD": "Y", "VFD": "N",
    }, headers=USER_AGENT)


def read_boe_rates(csv_text, series_id):
    # The Bank's CSV uses series headers rather than a separate unit field.
    # Only these official percentage-rate series are accepted.
    if series_id not in (BANK_RATE["series_id"], BANK_RATE["end_month_series_id"]):
        raise ValueError("Unexpected Bank of England rate series.")
    df = pd.read_csv(StringIO(csv_text), dtype=str)
    if df.empty or set(df.columns) != {"DATE", series_id}:
        raise ValueError(f"Bank of England CSV did not contain {series_id} observations.")
    df = df[["DATE", series_id]].rename(columns={"DATE": "date", series_id: RATE})
    df["date"] = pd.to_datetime(df["date"], format="%d %b %Y", errors="coerce")
    df[RATE] = pd.to_numeric(df[RATE], errors="coerce")
    if df["date"].isna().any() or not df[RATE].between(-100, 100, inclusive="neither").all():
        raise ValueError(f"Invalid date or Bank Rate in {series_id}.")
    if df["date"].duplicated().any():
        raise ValueError(f"Duplicate dates in {series_id}.")
    return df.sort_values("date").reset_index(drop=True)


def build_month_end_rates(daily, official_monthly, as_of):
    """Select the last rate on or before each completed month-end and verify it."""
    as_of = pd.Timestamp(as_of)
    if daily["date"].gt(as_of).any():
        raise ValueError("The daily Bank Rate response contains observations after retrieval day.")
    if not official_monthly["date"].dt.is_month_end.all():
        raise ValueError("Official end-month observations must fall on calendar month-ends.")

    confirmed = official_monthly.loc[official_monthly["date"] < as_of]
    validate_periodic_data(confirmed, RATE, "M", "month", "Bank Rate")
    if confirmed["date"].iloc[0].to_period("M") != daily["date"].iloc[0].to_period("M"):
        raise ValueError("The official end-month series is missing the start of the daily history.")

    observed = daily.rename(columns={"date": "source_observation_date"})
    monthly = pd.merge_asof(
        confirmed[["date"]], observed,
        left_on="date", right_on="source_observation_date", direction="backward",
    )
    if not monthly[RATE].eq(confirmed[RATE].to_numpy()).all():
        raise ValueError("Derived month-end rates differ from the official Bank of England end-month series.")

    monthly["change_pp"] = monthly[RATE].diff().round(8)
    monthly["change_bp"] = (monthly["change_pp"] * 100).round(8)
    return monthly


def add_real_rate(monthly, cpi):
    """Pair the nominal rate with observed annual CPI inflation for the same month."""
    result = monthly.copy()
    month = result["date"].dt.to_period("M")
    inflation = cpi.set_index(cpi["date"].dt.to_period("M"))[CPI["value_column"]]
    result["matched_cpi_annual_inflation_pct"] = month.map(inflation)
    price_factor = 1 + result["matched_cpi_annual_inflation_pct"] / 100
    if price_factor.le(0).any():
        raise ValueError("Annual CPI inflation must be greater than -100% for a real-rate calculation.")
    result[REAL_RATE] = ((1 + result[RATE] / 100) / price_factor - 1) * 100
    return result


def create_chart(df):
    fig, ax = plt.subplots(figsize=(12, 5.5), layout="constrained")
    ax.set_title("UK official Bank Rate", loc="left", fontsize=21, fontweight="bold", pad=14)
    ax.plot(df["date"], df[RATE], label="Month-end Bank Rate", color="#174873", linewidth=1.7)
    ax.plot(df["date"], df[REAL_RATE], "--", label="Backward-looking CPI-adjusted estimate", color="#08776B")
    ax.axhline(0, color="#687786", linewidth=0.9)
    ax.set_ylabel("Rate (% per year)")
    ax.set_xlabel("Sources: Bank of England (IUDBEDR, IUMBEDR) and ONS (D7G7)", loc="left", labelpad=12)
    ax.legend(loc="upper right", frameon=False)
    ax.grid(axis="y", color="#DCE4EB")
    ax.set_axisbelow(True)
    ax.spines[["top", "right", "left"]].set_visible(False)
    path = BANK_RATE["chart_file"]
    path.parent.mkdir(exist_ok=True)
    fig.savefig(path, dpi=240)
    plt.close(fig)


def main():
    try:
        daily = read_boe_rates(download_boe_series(BANK_RATE["series_id"]), BANK_RATE["series_id"])
        retrieved_at = datetime.now(timezone.utc)
        if daily["date"].iloc[0].date().isoformat() != BANK_RATE["first_observation"]:
            raise ValueError("The Bank of England daily response lacks its expected start date.")
        official_code = BANK_RATE["end_month_series_id"]
        official_monthly = read_boe_rates(download_boe_series(official_code), official_code)
        as_of = retrieved_at.astimezone(ZoneInfo(BANK_RATE["release_timezone"])).date()
        monthly = build_month_end_rates(daily, official_monthly, as_of)
        cpi, cpi_freshness = collect_ons_series(CPI)
        analysed = add_real_rate(monthly, cpi)

        try:
            policy_html = download_text(BANK_RATE["policy_url"], headers=USER_AGENT)
        except requests.RequestException as error:
            print(f"Bank of England policy schedule request failed: {error}")
            policy_html = ""

        latest = analysed.iloc[-1]
        matched = analysed.loc[analysed[REAL_RATE].notna()]
        freshness = bank_rate_freshness(
            daily["date"].iloc[-1].date(), float(daily[RATE].iloc[-1]), retrieved_at,
            bank_policy_metadata(policy_html), BANK_RATE["release_timezone"],
        )
        freshness.update({
            "daily_series_id": BANK_RATE["series_id"],
            "end_month_check_series_id": official_code,
            "source_page": BANK_RATE["source_page"],
            "policy_source_url": BANK_RATE["policy_url"],
            "latest_verified_month_end": latest["date"].date().isoformat(),
            "last_completed_calendar_month_end": (pd.Timestamp(as_of).replace(day=1) - pd.Timedelta(days=1)).date().isoformat(),
            "latest_real_rate_month_end": matched["date"].iloc[-1].date().isoformat() if not matched.empty else None,
            "cpi_input": cpi_freshness,
        })
        if freshness["latest_verified_month_end"] != freshness["last_completed_calendar_month_end"]:
            freshness["status"] += " The latest completed month-end is still awaiting official confirmation."
        BANK_RATE["data_file"].parent.mkdir(exist_ok=True)
        daily.to_csv(BANK_RATE["data_file"], index=False)
        analysed.to_csv(BANK_RATE["analysis_file"], index=False)
        BANK_RATE["freshness_file"].write_text(json.dumps(freshness, indent=2) + "\n", encoding="utf-8")
        create_chart(analysed)
    except (requests.RequestException, ValueError, KeyError, OSError) as error:
        print(f"Bank Rate pipeline error: {error}")
        return 1

    print(f"Bank Rate: {len(daily)} original daily observations and {len(analysed)} verified month-ends.")
    print(f"Latest daily rate: {freshness['latest_daily_bank_rate_pct']:.2f}% on {daily['date'].iloc[-1]:%d %B %Y}")
    print(f"Latest completed month-end: {latest['date']:%d %B %Y}, {latest[RATE]:.2f}% "
          f"({latest['change_pp']:+.2f} percentage points, {latest['change_bp']:+g} basis points on the month)")
    if not matched.empty:
        print(f"Backward-looking real rate estimate: {matched[REAL_RATE].iloc[-1]:+.2f}% "
              f"for {matched['date'].iloc[-1]:%B %Y}")
    print(f"Next scheduled MPC decision: {freshness['next_scheduled_decision'] or 'unavailable'}")
    print(f"Freshness: {freshness['status']}")
    if freshness["latest_verified_month_end"] < freshness["last_completed_calendar_month_end"]:
        print("The latest completed calendar month is awaiting end-month confirmation.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
