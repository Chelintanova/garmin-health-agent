"""Synthetic tests for actual measured Body Battery values."""

import unittest
from datetime import UTC, date, datetime, timedelta

from fake_garmin import FakeGarmin

from garmin_health_agent.core import report
from garmin_health_agent.normalization import (
    battery_samples,
    gmt_time,
    measured_battery_fields,
)


class BatteryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.day = date(2026, 12, 30)
        self.now = datetime(2026, 12, 30, 12, tzinfo=UTC)
        self.sleep = {
            "sleepStartTimestampGMT": "2026-12-29T19:00:00Z",
            "sleepEndTimestampGMT": "2026-12-30T04:00:00Z",
        }

    @staticmethod
    def reading(stamp: str, level: int):
        return gmt_time(stamp), level

    def test_midnight_and_latest(self):
        samples = [
            self.reading("2026-12-29T19:00:00Z", 20),
            self.reading("2026-12-30T04:00:00Z", 70),
            self.reading("2026-12-30T11:00:00Z", 40),
            self.reading("2026-12-30T13:00:00Z", 99),
        ]
        fields = measured_battery_fields(
            samples, self.sleep, self.day, self.now
        )
        self.assertEqual(fields["batterySleepDelta"], 50)
        self.assertEqual(fields["batteryLatest"], 40)
        self.assertEqual(
            fields["batterySleepStartAt"], "2026-12-29T19:00:00+00:00"
        )

    def test_gaps_and_unfinished(self):
        samples = [
            self.reading("2026-12-29T18:29:00Z", 20),
            self.reading("2026-12-30T04:31:00Z", 70),
        ]
        self.assertIsNone(
            measured_battery_fields(samples, self.sleep, self.day, self.now)[
                "batterySleepDelta"
            ]
        )
        self.assertIsNone(
            measured_battery_fields(
                samples, self.sleep, self.day, self.now.replace(hour=3)
            )["batterySleepEnd"]
        )
        self.assertIsNone(
            measured_battery_fields([], {}, self.day, self.now)[
                "batteryLatest"
            ]
        )

    def test_signed_delta_and_zero(self):
        samples = [
            self.reading("2026-12-29T18:50:00Z", 20),
            self.reading("2026-12-30T04:20:00Z", 0),
        ]
        fields = measured_battery_fields(
            samples, self.sleep, self.day, self.now
        )
        self.assertEqual(fields["batterySleepDelta"], -20)
        self.assertEqual(fields["batterySleepEnd"], 0)

    def test_descriptors_conflicts_aggregates(self):
        payload = [
            {
                "bodyBatteryValueDescriptorsDTOList": [
                    {
                        "bodyBatteryValueDescriptorIndex": 1,
                        "bodyBatteryValueDescriptorKey": "timestamp",
                    },
                    {
                        "bodyBatteryValueDescriptorIndex": 0,
                        "bodyBatteryValueDescriptorKey": "body_battery_level",
                    },
                ],
                "bodyBatteryValuesArray": [
                    [10, "2026-12-30T04:00:00Z"],
                    [12, "2026-12-30T04:00:00Z"],
                    [0, "2026-12-30T05:00:00Z"],
                    [101, "2026-12-30T06:00:00Z"],
                ],
            }
        ]
        self.assertEqual(
            list(battery_samples(payload)),
            [self.reading("2026-12-30T05:00:00Z", 0)],
        )
        self.assertEqual(
            list(battery_samples([{"minValue": 10, "maxValue": 90}])), []
        )
        self.assertIsNone(gmt_time(12345))

    def test_report_requests_preceding_date_and_30_day_baseline(self):
        class CapturingClient(FakeGarmin):
            def get_daily_body_battery(self, first, last):
                self.ranges.append((first, last))
                return super().get_daily_body_battery(first, last)

        client = CapturingClient()
        client.ranges = []
        output = report(client, 30, self.now)
        self.assertEqual(len(output["days"]), 30)
        self.assertEqual(client.ranges[0][0], self.day - timedelta(days=30))
        self.assertTrue(all((b - a).days <= 6 for a, b in client.ranges))
        self.assertTrue(output["days"][-1]["partial"])
        self.assertFalse(output["days"][0]["partial"])
        self.assertIsNone(output["days"][-1]["batterySleepDelta"])
