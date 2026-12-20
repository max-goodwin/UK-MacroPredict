"""Report observation dates alongside the provider's publication schedule."""

from datetime import timezone
import re
from zoneinfo import ZoneInfo

import pandas as pd


def parse_release_date(value):
    if not isinstance(value, str):
        return None
    parsed = pd.to_datetime(value, format="mixed", errors="coerce")
    return None if pd.isna(parsed) else parsed.date()


def ons_freshness_report(indicator, latest_observation, retrieved_at, description):
    """Use the schedule advertised in the ONS JSON response at retrieval time."""
    frequency = indicator["period_frequency"]
    latest_period = latest_observation.to_period(frequency)
    advertised_date = parse_release_date(description.get("date"))
    advertised_period = None
    if advertised_date is not None:
        advertised_period = pd.Period(advertised_date, freq=frequency)

    release_date = parse_release_date(description.get("releaseDate"))
    next_release = parse_release_date(description.get("nextRelease"))
    retrieval_day = retrieved_at.astimezone(ZoneInfo(indicator["release_timezone"])).date()

    if advertised_period is not None and advertised_period != latest_period:
        status = "Latest observation differs from the period advertised by ONS. Check the series."
    elif release_date is None or next_release is None or advertised_period is None:
        status = "ONS publication metadata is incomplete. Freshness could not be confirmed."
    elif retrieval_day < release_date or next_release <= release_date:
        status = "ONS release dates are inconsistent. Check the publication schedule."
    elif retrieval_day >= next_release:
        status = "Scheduled release date reached. Check ONS for a newer release or an updated schedule."
    else:
        status = "Latest observation matches the ONS response metadata. Next scheduled release is pending."

    return {
        "indicator": indicator["name"],
        "publisher": indicator["publisher"],
        "series_id": indicator["series_id"],
        "dataset_id": indicator["dataset_id"],
        "frequency": indicator["frequency"],
        "unit": indicator["unit"],
        "source_url": indicator["source_url"],
        "source_page": indicator["source_page"],
        "latest_observation_date": latest_observation.date().isoformat(),
        "latest_observation_period": str(latest_period),
        "retrieved_at_utc": retrieved_at.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "advertised_latest_period": str(advertised_period) if advertised_period is not None else None,
        "release_date": release_date.isoformat() if release_date is not None else None,
        "next_scheduled_release_date": next_release.isoformat() if next_release is not None else None,
        "status": status,
    }


def bank_policy_metadata(html):
    """Read the rate and dates shown on the Bank's public policy page."""
    rate = re.search(r'Current Bank Rate\s*<span[^>]*>\s*([\d.]+)\s*%', html, re.IGNORECASE)
    next_due = re.search(r'Next due:\s*(\d{1,2} [A-Za-z]+ \d{4})', html)
    published = re.search(r'Published on\s+(\d{1,2} [A-Za-z]+ \d{4})', html)
    return {
        "advertised_current_rate_pct": float(rate[1]) if rate else None,
        "next_scheduled_decision": next_due[1] if next_due else None,
        "latest_decision_published": published[1] if published else None,
    }


def bank_rate_freshness(latest_date, latest_rate, retrieved_at, policy, release_timezone):
    local_day = retrieved_at.astimezone(ZoneInfo(release_timezone)).date()
    decision = parse_release_date(policy["latest_decision_published"])
    next_due = parse_release_date(policy["next_scheduled_decision"])
    advertised_rate = policy["advertised_current_rate_pct"]
    # Exclude today's potentially unpublished observation. Allow for weekends and bank holidays.
    weekdays_since_observation = len(pd.bdate_range(
        latest_date + pd.Timedelta(days=1), local_day - pd.Timedelta(days=1),
    ))
    if advertised_rate is not None and latest_rate != advertised_rate:
        status = "Daily Bank Rate differs from the rate advertised on the Bank policy page. Check the source."
    elif decision is None or next_due is None or advertised_rate is None:
        status = "Bank policy schedule or current rate unavailable. Freshness could not be confirmed."
    elif local_day < decision or next_due <= decision:
        status = "Bank policy dates are inconsistent. Check the publication schedule."
    elif local_day >= next_due:
        status = "Scheduled MPC decision date reached. Check for the latest announcement."
    elif latest_date < decision:
        status = "Daily observations predate the latest policy announcement. Check the series for an update."
    elif weekdays_since_observation >= 5:
        status = "No daily observation for at least five elapsed weekdays. Check the Bank's data feed."
    else:
        status = "Daily rate matches the Bank's published rate. The next scheduled MPC decision is pending."

    return {
        "retrieved_at_utc": retrieved_at.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "latest_daily_observation": latest_date.isoformat(),
        "latest_daily_bank_rate_pct": latest_rate,
        "elapsed_weekdays_since_daily_observation": weekdays_since_observation,
        "advertised_current_rate_pct": advertised_rate,
        "latest_decision_published": decision.isoformat() if decision is not None else None,
        "next_scheduled_decision": next_due.isoformat() if next_due is not None else None,
        "status": status,
    }
