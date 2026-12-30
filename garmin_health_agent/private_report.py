"""Private service-binding request adapter for the existing OAuth gateway."""

import re
from datetime import datetime

from garmin_health_agent.normalization import (
    for_date,
    nested,
    normalize_report,
    number,
)

SOURCE_NAMES = {"daily", "sleep", "hrv", "bodyBattery", "activities"}


def gateway_report(payload: dict) -> dict:
    """Return a TS-compatible report without IO or persistent state."""
    if not isinstance(payload, dict) or set(payload) != {
        "days",
        "asOf",
        "sources",
    }:
        raise ValueError("Invalid request")
    days = payload["days"]
    if type(days) is not int or not 1 <= days <= 30:
        raise ValueError("Invalid days")
    now = datetime.fromisoformat(payload["asOf"])
    if now.utcoffset() is None:
        raise ValueError("Timezone required")
    sources = payload["sources"]
    if not isinstance(sources, dict) or set(sources) != SOURCE_NAMES:
        raise ValueError("Invalid sources")
    for record in sources.values():
        if not isinstance(record, dict) or set(record) != {"status", "value"}:
            raise ValueError("Invalid source")
        if not isinstance(record["status"], str) or not re.fullmatch(
            r"(ok|empty|error|HTTP [1-5][0-9]{2})", record["status"]
        ):
            raise ValueError("Invalid source status")
    result = normalize_report(sources, days, now)
    rows = []
    for day in result["days"]:
        daily = for_date(sources["daily"]["value"], day["date"])
        row = {
            "date": day["date"],
            "steps": day["steps"],
            "kcal": day["totalCaloriesKcal"],
            "activeKcal": day["activeCaloriesKcal"],
            "restingHR": day["restingHeartRateBpm"],
            "stress": day["averageStressLevel"],
            "batteryMorning": number(
                nested(daily, "bodyBattery", "atWakeValue")
            ),
            "batteryMin": number(nested(daily, "bodyBattery", "minValue")),
            "batteryMax": number(nested(daily, "bodyBattery", "maxValue")),
            "batteryCharged": number(
                nested(daily, "bodyBattery", "chargedValue")
            ),
            "batteryDrained": number(
                nested(daily, "bodyBattery", "drainedValue")
            ),
            "hrvMs": day["nightHrvMs"],
            "sleepSeconds": day["sleepDurationSeconds"],
            "score": day["sleepScore"],
            "lightSeconds": day["lightSleepSeconds"],
            "deepSeconds": day["deepSleepSeconds"],
            "remSeconds": day["remSleepSeconds"],
            "awakeSeconds": day["awakeSleepSeconds"],
            "workouts": [
                {"sport": a["activityType"], "seconds": a["durationSeconds"]}
                for a in day["activities"]
            ]
            if day["activities"] is not None
            else None,
        }
        row.update(
            {
                name: day[name]
                for name in (
                    "batteryLatest",
                    "batteryLatestAt",
                    "batterySleepStart",
                    "batterySleepStartAt",
                    "batterySleepEnd",
                    "batterySleepEndAt",
                    "batterySleepDelta",
                )
            }
        )
        rows.append(row)
    failures = [
        name
        for name, response in sources.items()
        if response["status"] not in ("ok", "empty")
    ]
    failed = [
        "HRV" if name == "hrv" else name
        for name in failures
        if name != "bodyBattery"
    ]
    return {
        "asOf": result["asOf"],
        "failed": failed,
        "optionalFailed": ["bodyBattery"] if "bodyBattery" in failures else [],
        "rows": rows,
    }
