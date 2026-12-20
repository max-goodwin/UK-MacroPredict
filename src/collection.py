"""Download public data and collect validated ONS monthly observations."""

from datetime import datetime, timezone
from time import sleep

import requests

if __package__:
    from .config import REQUEST_TIMEOUT_SECONDS
    from .observations import prepare_ons_series
else:
    from config import REQUEST_TIMEOUT_SECONDS
    from observations import prepare_ons_series


RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}


def get_response(url, **kwargs):
    """Retry transient GET failures twice, with separate connection and read timeouts."""
    for attempt in range(3):
        try:
            response = requests.get(url, timeout=(8, REQUEST_TIMEOUT_SECONDS), **kwargs)
            response.raise_for_status()
            return response
        except requests.exceptions.SSLError:
            raise
        except requests.exceptions.HTTPError as error:
            if error.response is None or error.response.status_code not in RETRYABLE_STATUS or attempt == 2:
                raise
            retry_after = error.response.headers.get("Retry-After", "")
            delay = min(10, int(retry_after)) if retry_after.isdigit() else 2 ** attempt
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError):
            if attempt == 2:
                raise
            delay = 2 ** attempt
        sleep(delay)


def download_json(url):
    return get_response(url).json()


def download_text(url, params=None, headers=None):
    return get_response(url, params=params, headers=headers).text


def collect_ons_series(indicator):
    payload = download_json(indicator["source_url"])
    return prepare_ons_series(payload, indicator, datetime.now(timezone.utc))
