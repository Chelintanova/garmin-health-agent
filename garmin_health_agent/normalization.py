"""Pure normalization, shared by CPython and Cloudflare Python Workers."""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any

MSK = timezone(timedelta(hours=3), "MSK")
METRICS = {
    "totalSteps": ("Шаги", "шагов"),
    "restingHeartRate": ("Пульс в покое", "уд/мин"),
    "averageStressLevel": ("Средний стресс", "баллов"),
}
type Record = dict[str, Any]
type Number = int | float


def moscow_dates(days: int, now: datetime) -> Iterator[date]:
    """Yield inclusive Moscow dates, oldest first."""
    if type(days) is not int or not 1 <= days <= 30 or now.utcoffset() is None:
        raise ValueError("Expected 1–30 days and an aware timestamp")
    today = now.astimezone(MSK).date()
    return (
        today - timedelta(days=offset)
        for offset in range(
            days - 1,
            -1,
            -1,
        )
    )


def records(value: Any) -> Iterator[Record]:
    """Yield records from array and SDK data-envelope responses."""
    if isinstance(value, dict):
        value = value.get("data", [value])
    if not isinstance(value, list):
        return iter(())
    return (row for row in value if isinstance(row, dict))


def for_date(value: Any, day: str) -> Record:
    """Find a Garmin record with the requested calendar label."""
    return next(
        (row for row in records(value) if row.get("calendarDate") == day),
        {},
    )


def number(value: Any) -> Number | None:
    """Keep finite, nonnegative numbers including measured zero."""
    if type(value) in (int, float) and 0 <= value < float("inf"):
        return value
    return None


def nested(row: Record, *keys: str) -> Any:
    """Read a nested response field, accepting absent or null blocks."""
    value: Any = row
    for key in keys:
        value = value.get(key) if isinstance(value, dict) else None
    return value


def daily_fields(row: Record) -> dict[str, Number | None]:
    """Normalize V2 fields and support legacy flat rows."""
    paths = {
        "totalSteps": ("movement", "steps", "value"),
        "restingHeartRate": ("heartRate", "restingValue"),
        "averageStressLevel": ("stress", "avgLevel"),
        "totalKilocalories": ("calories", "burnedTotal"),
        "activeKilocalories": ("calories", "burnedActive"),
    }
    return {
        key: (
            current
            if (current := number(nested(row, *path))) is not None
            else number(row.get(key))
        )
        for key, path in paths.items()
    }


def metrics(payload: Record, day: str) -> dict[str, Number]:
    """Extract the legacy CLI metrics from either fresh or stored data."""
    row = for_date(payload["daily"], day)
    values = daily_fields(row)
    return {
        key: value for key in METRICS if (value := values[key]) is not None
    }


def sleep_fields(row: Record) -> Record:
    """Map sleep summary durations in seconds and the overall score."""
    scores = row.get("sleepScores")
    overall = scores.get("overall") if isinstance(scores, dict) else None
    score = (
        overall.get("value")
        if isinstance(overall, dict)
        else row.get("sleepScore")
    )
    fields = {
        "sleepDurationSeconds": "sleepTimeSeconds",
        "lightSleepSeconds": "lightSleepSeconds",
        "deepSleepSeconds": "deepSleepSeconds",
        "remSleepSeconds": "remSleepSeconds",
        "awakeSleepSeconds": "awakeSleepSeconds",
    }
    return {
        **{key: number(row.get(source)) for key, source in fields.items()},
        "sleepScore": number(score),
    }


def gmt_time(start: Any) -> datetime | None:
    """Read a Garmin GMT timestamp as Moscow time."""
    if type(start) in (int, float):
        try:
            if not 946684800000 <= start < 4102444800000:
                return None
            return datetime.fromtimestamp(start / 1000, tz=MSK)
        except (ValueError, OverflowError, OSError):
            return None
    if (
        not isinstance(start, str)
        or len(start) < 16
        or start[10] not in ("T", " ")
    ):
        return None
    try:
        timestamp = datetime.fromisoformat(start)
    except ValueError:
        return None
    if timestamp.utcoffset() is None:
        timestamp = timestamp.replace(tzinfo=UTC)
    return timestamp.astimezone(MSK)


def battery_samples(value: Any) -> Iterator[tuple[datetime, Number]]:
    """Read timestamps and levels using the Garmin descriptors."""
    seen: dict[datetime, Number | None] = {}
    for row in records(value):
        descriptors = {
            entry["bodyBatteryValueDescriptorKey"]
            .replace("_", "")
            .casefold(): entry.get("bodyBatteryValueDescriptorIndex")
            for entry in records(
                row.get("bodyBatteryValueDescriptorDTOList")
                or row.get("bodyBatteryValueDescriptorsDTOList")
            )
            if isinstance(entry.get("bodyBatteryValueDescriptorKey"), str)
        }
        stamp = descriptors.get("timestamp")
        level = descriptors.get("bodybatterylevel")
        if (
            type(stamp) is not int
            or type(level) is not int
            or min(stamp, level) < 0
            or stamp == level
        ):
            continue
        values = row.get("bodyBatteryValuesArray")
        for sample in values if isinstance(values, list) else ():
            if isinstance(sample, list) and len(sample) > max(stamp, level):
                timestamp = gmt_time(sample[stamp])
                reading = number(sample[level])
                if (
                    timestamp is not None
                    and reading is not None
                    and reading <= 100
                ):
                    if timestamp not in seen:
                        seen[timestamp] = reading
                    elif seen[timestamp] != reading:
                        seen[timestamp] = None
    for timestamp, reading in sorted(seen.items()):
        if reading is not None:
            yield timestamp, reading


def battery_fields(
    daily: Record,
    sleep: Record,
    samples: list[tuple[datetime, Number]],
    day: date,
    now: datetime,
) -> tuple[Number | None, Number | None]:
    """Pick a reading near wake-up and the latest from 18:00 MSK."""
    wake = gmt_time(sleep.get("sleepEndTimestampGMT"))
    morning = number(daily.get("bodyBatteryAtWakeTime"))
    evening: Number | None = None
    if morning is None and wake is not None and wake.date() == day:
        nearby = [
            item
            for item in samples
            if abs(item[0] - wake) <= timedelta(minutes=30)
        ]
        if nearby:
            morning = min(nearby, key=lambda item: abs(item[0] - wake))[1]
    evenings = [
        item for item in samples if item[0].hour >= 18 and item[0] <= now
    ]
    if evenings:
        evening = max(evenings, key=lambda item: item[0])[1]
    elif day < now.astimezone(MSK).date():
        evening = number(nested(daily, "bodyBattery", "endOfDayValue"))
    return morning, evening


def measured_battery_fields(
    samples: list[tuple[datetime, Number]],
    sleep: Record,
    day: date,
    now: datetime,
) -> Record:
    """Return timestamped actual samples around a completed night only."""
    valid = [item for item in samples if item[0] <= now]
    latest = max(
        (item for item in valid if item[0].date() == day),
        default=None,
        key=lambda item: item[0],
    )
    start = gmt_time(sleep.get("sleepStartTimestampGMT"))
    end = gmt_time(sleep.get("sleepEndTimestampGMT"))
    completed = (
        start is not None
        and end is not None
        and start < end <= now
        and end - start <= timedelta(days=1)
        and end.date() == day
    )

    def nearest(stamp: datetime) -> tuple[datetime, Number] | None:
        return min(
            (
                item
                for item in valid
                if abs(item[0] - stamp) <= timedelta(minutes=30)
            ),
            default=None,
            key=lambda item: (abs(item[0] - stamp), item[0]),
        )

    before = nearest(start) if completed and start else None
    after = nearest(end) if completed and end else None

    def display(item: tuple[datetime, Number] | None) -> str | None:
        return (
            item[0].astimezone(UTC).isoformat() if item is not None else None
        )

    return {
        "batteryLatest": latest[1] if latest else None,
        "batteryLatestAt": display(latest),
        "batterySleepStart": before[1] if before else None,
        "batterySleepStartAt": display(before),
        "batterySleepEnd": after[1] if after else None,
        "batterySleepEndAt": display(after),
        "batterySleepDelta": after[1] - before[1]
        if before and after and before[0] < after[0]
        else None,
    }


def normalize_report(
    sources: dict[str, Record],
    days: int,
    now: datetime,
) -> Record:
    """Map sparse source responses without IO or Garmin credentials."""
    dates = list(moscow_dates(days, now))
    first, last = dates[0], dates[-1]
    hrv_data = sources["hrv"]["value"]
    if isinstance(hrv_data, dict) and "hrvSummaries" in hrv_data:
        hrv_data = hrv_data["hrvSummaries"]
    samples = list(battery_samples(sources["bodyBattery"]["value"]))
    output = []
    for day in dates:
        label = day.isoformat()
        daily = for_date(sources["daily"]["value"], label)
        sleep = for_date(sources["sleep"]["value"], label)
        hrv = for_date(hrv_data, label)
        values = daily_fields(daily)
        morning, evening = battery_fields(
            daily,
            sleep,
            [
                item
                for item in samples
                if item[0].date() == day and item[0] <= now
            ],
            day,
            now,
        )
        workouts = []
        for row in records(sources["activities"]["value"]):
            start = gmt_time(row.get("startTimeGMT"))
            if start is not None and start.date() == day and start <= now:
                kind = nested(row, "activityType", "typeKey")
                workouts.append(
                    {
                        "activityType": kind
                        if isinstance(kind, str)
                        else None,
                        "durationSeconds": number(row.get("duration")),
                        "caloriesKcal": number(row.get("calories")),
                    }
                )
        activity_status = sources["activities"]["status"]
        output.append(
            {
                "date": label,
                "partial": day == last,
                **sleep_fields(sleep),
                "nightHrvMs": number(hrv.get("lastNightAvg")),
                "restingHeartRateBpm": values["restingHeartRate"],
                **measured_battery_fields(samples, sleep, day, now),
                "bodyBatteryMorning": morning,
                "bodyBatteryEvening": evening,
                "averageStressLevel": values["averageStressLevel"],
                "steps": values["totalSteps"],
                "totalCaloriesKcal": values["totalKilocalories"],
                "activeCaloriesKcal": values["activeKilocalories"],
                "activities": workouts
                if activity_status
                in (
                    "ok",
                    "empty",
                )
                else None,
            }
        )
    return {
        "asOf": now.astimezone(UTC).isoformat(),
        "timezone": "Europe/Moscow",
        "startDate": first.isoformat(),
        "endDate": last.isoformat(),
        "days": output,
        "sources": {
            name: response["status"] for name, response in sources.items()
        },
    }
