"""Test the private Worker adapter without Cloudflare or Garmin credentials."""

import unittest
from datetime import date

from fake_garmin import FakeGarmin

from garmin_health_agent.private_report import gateway_report


class PrivateReportTest(unittest.TestCase):
    def payload(self):
        client = FakeGarmin()
        day = date(2026, 12, 1)
        return {
            "days": 1,
            "asOf": "2026-12-01T20:00:00+03:00",
            "sources": {
                "daily": {
                    "status": "ok",
                    "value": client.get_daily_summaries(day, day),
                },
                "sleep": {
                    "status": "ok",
                    "value": client.get_daily_sleep_summaries(day, day),
                },
                "hrv": {
                    "status": "ok",
                    "value": client.get_daily_hrv_summaries(day, day),
                },
                "bodyBattery": {
                    "status": "ok",
                    "value": client.get_daily_body_battery(day, day),
                },
                "activities": {"status": "empty", "value": []},
            },
        }

    def test_gateway_contract(self):
        parsed = gateway_report(self.payload())
        self.assertEqual(len(parsed["rows"]), 1)
        self.assertEqual(parsed["rows"][0]["steps"], 0)
        self.assertEqual(parsed["rows"][0]["batteryLatest"], 34)
        self.assertIsNone(parsed["rows"][0]["batterySleepDelta"])
        self.assertEqual(parsed["failed"], [])

    def test_optional_failure_and_privacy(self):
        data = self.payload()
        data["sources"]["bodyBattery"] = {"status": "HTTP 503", "value": None}
        result = gateway_report(data)
        self.assertEqual(result["optionalFailed"], ["bodyBattery"])
        self.assertEqual(result["failed"], [])
        self.assertIsNone(result["rows"][0]["batteryLatest"])
        data["sources"]["cycle"] = {"status": "ok", "value": None}
        with self.assertRaises(ValueError):
            gateway_report(data)
