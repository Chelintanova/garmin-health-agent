"""Synthetic Garmin responses used by unit and integration tests."""

from datetime import date
from typing import Self

from garmin_personal_api.errors import HttpError


class FakeGarmin:
    """Supply sparse responses matching the Personal API envelopes."""

    def __enter__(self) -> Self:
        """Return the synthetic client."""
        return self

    def __exit__(self, *exc: object) -> None:
        """Close the synthetic client."""

    def get_daily_summaries(self, first: date, last: date) -> dict:
        """Supply one nested day and leave the other dates absent."""
        return {
            "data": [
                {
                    "calendarDate": last.isoformat(),
                    "movement": {"steps": {"value": 0}},
                    "heartRate": {"restingValue": 55},
                    "stress": {"avgLevel": 19},
                    "calories": {"burnedActive": 125, "burnedTotal": 2100},
                }
            ]
        }

    def get_daily_sleep_summaries(self, first: date, last: date) -> list:
        """Supply the overall score and sleep phases in seconds."""
        return [
            {
                "calendarDate": last.isoformat(),
                "sleepTimeSeconds": 27000,
                "lightSleepSeconds": 18000,
                "deepSleepSeconds": 5400,
                "remSleepSeconds": 3600,
                "awakeSleepSeconds": 0,
                "sleepScores": {"overall": {"value": 81}},
                "sleepEndTimestampGMT": f"{last}T04:00:00Z",
            }
        ]

    def get_daily_hrv_summaries(self, first: date, last: date) -> dict:
        """Supply the date-range HRV envelope."""
        return {
            "hrvSummaries": [
                {
                    "calendarDate": last.isoformat(),
                    "lastNightAvg": 44,
                }
            ]
        }

    def get_daily_body_battery(self, first: date, last: date) -> list:
        """Supply descriptor-indexed wake and evening samples."""
        return [
            {
                "calendarDate": last.isoformat(),
                "bodyBatteryValueDescriptorDTOList": [
                    {
                        "bodyBatteryValueDescriptorIndex": 1,
                        "bodyBatteryValueDescriptorKey": "timestamp",
                    },
                    {
                        "bodyBatteryValueDescriptorIndex": 0,
                        "bodyBatteryValueDescriptorKey": "bodyBatteryLevel",
                    },
                ],
                "bodyBatteryValuesArray": [
                    [82, f"{last}T04:05:00Z"],
                    [34, f"{last}T16:55:00Z"],
                ],
            }
        ]

    def search_activities(self, **kwargs: object) -> list:
        """Supply a workout just after midnight in Moscow."""
        return [
            {
                "startTimeGMT": "2026-11-30 21:05:00",
                "duration": 1500,
                "calories": 100,
                "activityType": {"typeKey": "running"},
            }
        ]

    def get_daily_sleep(self, day: date) -> dict:
        """Supply an existing CLI snapshot."""
        return {"calendarDate": day.isoformat()}

    get_daily_hrv = get_daily_sleep
    get_daily_spo2 = get_daily_sleep
    get_menstrual_cycle_summary = get_daily_sleep

    def get_menstrual_cycle_day_view(self, day: date, today: date) -> None:
        """Simulate a missing optional private record."""
        raise HttpError(
            status_code=404,
            method="GET",
            url="",
            response_text="",
        )
