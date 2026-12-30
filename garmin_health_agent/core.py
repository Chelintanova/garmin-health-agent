"""Read Garmin data and normalize Moscow calendar reports."""

import os
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from threading import Lock
from typing import Any

from garmin_personal_api import (
    GarminPersonalApiClient,
    PersonalApiAuthenticator,
)
from garmin_personal_api.api_keys import resolve_api_key
from garmin_personal_api.errors import HttpError
from requests.exceptions import RequestException

from garmin_health_agent.normalization import (
    METRICS,
    MSK,
    Record,
    for_date,
    metrics,
    moscow_dates,
    normalize_report,
    records,
    sleep_fields,
)

__all__ = ["METRICS", "MSK", "Record", "metrics", "moscow_dates", "report"]

ROOT = Path(__file__).resolve().parents[1]
TOKEN_LOCK = Lock()


def client_factory() -> GarminPersonalApiClient:
    """Exchange the configured key and reuse the SDK's local token cache."""
    cache = Path(
        os.environ.get(
            "GARMIN_TOKEN_CACHE",
            ROOT / ".secrets" / "garmin-token.json",
        )
    )
    cache.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (
        TOKEN_LOCK,
        PersonalApiAuthenticator(
            timeout=15,
            bearer_token_cache_file=cache,
        ) as auth,
    ):
        token = auth.obtain_token(resolve_api_key())
    return GarminPersonalApiClient(token.access_token, timeout=15)


def optional(
    call: Callable[..., Any],
    *args: Any,
    partial: bool = False,
    **kwargs: Any,
) -> Record:
    """Capture endpoint status and retain CLI retries by default."""
    try:
        value = call(*args, **kwargs)
    except HttpError as exc:
        if not partial and exc.status_code not in (403, 404, 204):
            raise
        return {"status": f"HTTP {exc.status_code}", "value": None}
    except (RequestException, ValueError):
        if not partial:
            raise
        return {"status": "error", "value": None}
    return {"status": "ok" if value else "empty", "value": value}


def collect(
    client: GarminPersonalApiClient,
    day: date,
    today: date,
) -> Record:
    """Read the endpoints used by the existing local snapshot format."""
    return {
        "daily": client.get_daily_summaries(day, day),
        "sleep": optional(client.get_daily_sleep, day),
        "hrv": optional(client.get_daily_hrv, day),
        "spo2": optional(client.get_daily_spo2, day),
        "cycle_summary": {"status": "not_requested", "value": None},
        "cycle_day": {"status": "not_requested", "value": None},
    }


def one_night(client: GarminPersonalApiClient, day: date) -> Record:
    """Read sleep for the requested wake-up date."""
    response = optional(
        client.get_daily_sleep_summaries,
        day,
        day,
        partial=True,
    )
    label = day.isoformat()
    return {
        "date": label,
        **sleep_fields(for_date(response["value"], label)),
        "status": response["status"],
    }


def activities(
    client: GarminPersonalApiClient,
    first: date,
    last: date,
) -> list[Record]:
    """Page through workouts, including adjacent Garmin dates."""
    rows: list[Record] = []
    for offset in range(0, 1000, 20):
        response = client.search_activities(
            start=offset,
            limit=20,
            start_date=first - timedelta(days=1),
            end_date=last + timedelta(days=1),
        )
        page = list(records(response))
        rows.extend(page)
        if len(page) < 20:
            return rows
    raise ValueError("Activity pagination limit reached")


def read_chunks(
    call: Callable[..., Any], first: date, last: date, size: int
) -> Record:
    """Read bounded date chunks and keep fail-closed optional source status."""
    rows: list[Record] = []
    statuses = []
    cursor = first
    while cursor <= last:
        end = min(last, cursor + timedelta(days=size - 1))
        result = optional(call, cursor, end, partial=True)
        statuses.append(result["status"])
        value = result["value"]
        if isinstance(value, dict) and "hrvSummaries" in value:
            value = value["hrvSummaries"]
        rows.extend(records(value))
        cursor = end + timedelta(days=1)
    errors = [status for status in statuses if status not in ("ok", "empty")]
    return {
        "value": rows,
        "status": errors[0] if errors else ("ok" if rows else "empty"),
    }


def report(
    client: GarminPersonalApiClient, days: int, now: datetime
) -> Record:
    """Read the report sources, including the preceding Body Battery date."""
    dates = list(moscow_dates(days, now))
    first, last = dates[0], dates[-1]
    sources = {
        "daily": optional(
            client.get_daily_summaries, first, last, partial=True
        ),
        "sleep": optional(
            client.get_daily_sleep_summaries, first, last, partial=True
        ),
        "hrv": read_chunks(client.get_daily_hrv_summaries, first, last, 28),
        "bodyBattery": read_chunks(
            client.get_daily_body_battery, first - timedelta(days=1), last, 7
        ),
        "activities": optional(activities, client, first, last, partial=True),
    }
    return normalize_report(sources, days, now)
