# UK MacroPredict
# First data collection program
# Source: Office for National Statistics (ONS)

from datetime import datetime, timezone
import json

import requests

if __package__:
    from .collection import download_json
    from .config import CPI
    from .observations import clean_ons_monthly_data, prepare_ons_series, validate_periodic_data
else:
    from collection import download_json
    from config import CPI
    from observations import clean_ons_monthly_data, prepare_ons_series, validate_periodic_data

# --------------------------------------------------
# 1. PROJECT SETTINGS
# --------------------------------------------------

API_URL = CPI["source_url"]


# --------------------------------------------------
# 2. DOWNLOAD DATA
# --------------------------------------------------

def download_inflation_data():

    print("Connecting to the ONS API...")

    data = download_json(API_URL)

    print("Successfully connected to ONS.")

    return data

# --------------------------------------------------
# 3. CLEAN AND ORGANISE DATA
# --------------------------------------------------

def clean_inflation_data(data):

    df = clean_ons_monthly_data(data, CPI["value_column"])
    validate_monthly_data(df)

    minimum = CPI["minimum_observations"]
    if len(df) < minimum:
        raise ValueError(
            f"Only {len(df)} observations found. "
            f"Expected at least {minimum} monthly observations."
        )

    print(f"Monthly data verified: {len(df)} observations, no missing or duplicate months.")

    return df


def validate_monthly_data(df):
    """Require a readable rate for exactly one observation per calendar month."""
    validate_periodic_data(df, CPI["value_column"], CPI["period_frequency"], "month", "inflation rate")


# --------------------------------------------------
# 4. SAVE DATASET
# --------------------------------------------------

def save_data(df):

    file_path = CPI["data_file"]
    file_path.parent.mkdir(exist_ok=True)
    df.to_csv(file_path, index=False)

    print(f"\nDataset saved successfully: {file_path}")


# --------------------------------------------------
# 5. DISPLAY ECONOMIC SUMMARY
# --------------------------------------------------

def display_summary(df):

    latest = df.iloc[-1]

    print("\n" + "=" * 40)
    print("       UK MACROPREDICT")
    print("       ECONOMIC SUMMARY")
    print("=" * 40)

    print(f"\nObservations collected: {len(df)}")

    print(
        f"Latest observation: "
        f"{latest['date'].strftime('%B %Y')}"
    )

    print(
        f"Latest CPI inflation: "
        f"{latest['inflation_rate']:.2f}%"
    )

    if len(df) >= 2:

        previous = df.iloc[-2]

        change = (
            latest["inflation_rate"]
            - previous["inflation_rate"]
        )

        print(f"Previous inflation: {previous['inflation_rate']:.2f}%")
        print(f"Monthly change in annual rate: {change:+.2f} percentage points")

    print("\nDataset date range:")
    print(df["date"].min().strftime("%B %Y"))
    print("to")
    print(df["date"].max().strftime("%B %Y"))

    print("\n" + "=" * 40)


# --------------------------------------------------
# 6. RUN THE PROGRAM
# --------------------------------------------------

def main():

    try:

        raw_data = download_inflation_data()
        retrieved_at = datetime.now(timezone.utc)

        inflation_data, report = prepare_ons_series(raw_data, CPI, retrieved_at)

        save_data(inflation_data)
        report_path = CPI["freshness_file"]
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

        display_summary(inflation_data)
        print(f"Retrieved at (UTC): {report['retrieved_at_utc']}")
        print(f"ONS release date: {report['release_date'] or 'unavailable'}")
        print(f"Next scheduled ONS release: {report['next_scheduled_release_date'] or 'unavailable'}")
        print(f"Freshness: {report['status']}")
        print(f"Freshness report saved to: {report_path}")

    except requests.exceptions.RequestException as error:

        print(f"\nNetwork/API error: {error}")
        return 1

    except (ValueError, KeyError) as error:

        print(f"\nData processing error: {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
