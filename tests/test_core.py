"""Unit tests for Garmin normalization and OAuth decisions."""

import time
import unittest
from datetime import UTC, datetime
from unittest.mock import patch

from fake_garmin import FakeGarmin
from garmin_personal_api.errors import HttpError

from garmin_health_agent.core import metrics, moscow_dates, report
from garmin_health_agent.mcp.oauth import OAuth


class CoreTest(unittest.TestCase):
    """Cover timezone edges and sparse metric reports."""

    def test_midnight_and_range(self) -> None:
        """Treat 21:00 UTC as the next day and reject out-of-range inputs."""
        before = datetime(2026, 11, 30, 20, 59, tzinfo=UTC)
        after = datetime(2026, 11, 30, 21, tzinfo=UTC)
        self.assertEqual(
            next(moscow_dates(1, before)).isoformat(),
            "2026-11-30",
        )
        days = list(moscow_dates(7, after))
        self.assertEqual(
            [days[0].isoformat(), days[-1].isoformat()],
            ["2026-11-25", "2026-12-01"],
        )
        for invalid in (False, 0, 31, 1.5):
            with self.assertRaises(ValueError):
                moscow_dates(invalid, after)

    def test_metrics_and_zero(self) -> None:
        """Normalize report metrics and preserve measured zero."""
        now = datetime(2026, 12, 1, 17, tzinfo=UTC)
        result = report(FakeGarmin(), 7, now)
        self.assertEqual(len(result["days"]), 7)
        today = result["days"][-1]
        self.assertTrue(today["partial"])
        expected = {
            "sleepDurationSeconds": 27000,
            "lightSleepSeconds": 18000,
            "deepSleepSeconds": 5400,
            "remSleepSeconds": 3600,
            "awakeSleepSeconds": 0,
            "sleepScore": 81,
            "steps": 0,
            "nightHrvMs": 44,
            "restingHeartRateBpm": 55,
            "averageStressLevel": 19,
            "activeCaloriesKcal": 125,
            "totalCaloriesKcal": 2100,
            "bodyBatteryMorning": 82,
            "bodyBatteryEvening": 34,
            "activities": [
                {
                    "activityType": "running",
                    "durationSeconds": 1500,
                    "caloriesKcal": 100,
                }
            ],
        }
        for key, value in expected.items():
            self.assertEqual(today[key], value, key)
        self.assertIsNone(result["days"][0]["steps"])
        self.assertEqual(result["days"][0]["activities"], [])
        self.assertFalse(result["days"][0]["partial"])

    def test_endpoint_failure_and_morning(self) -> None:
        """Keep good sources after an independent HTTP failure."""
        error = HttpError(
            status_code=503,
            method="GET",
            url="",
            response_text="",
        )
        now = datetime(2026, 12, 1, 9, tzinfo=UTC)
        with patch.object(
            FakeGarmin,
            "get_daily_hrv_summaries",
            side_effect=error,
        ):
            result = report(FakeGarmin(), 1, now)
        self.assertEqual(result["sources"]["hrv"], "HTTP 503")
        self.assertIsNone(result["days"][0]["nightHrvMs"])
        self.assertIsNone(result["days"][0]["bodyBatteryEvening"])
        self.assertEqual(result["days"][0]["steps"], 0)

    def test_legacy_flat_record(self) -> None:
        """Keep metrics from pre-existing SQLite payloads."""
        record = {
            "daily": {
                "data": [
                    {
                        "calendarDate": "2026-12-01",
                        "totalSteps": 5,
                    }
                ]
            }
        }
        self.assertEqual(metrics(record, "2026-12-01"), {"totalSteps": 5})


class OAuthTest(unittest.TestCase):
    """Verify every required token claim."""

    def test_owner_audience_scope_issuer_and_expiry(self) -> None:
        """Reject tokens that fail any required claim check."""
        issuer = "https://issuer.example"
        resource = "https://garmin.example/mcp"
        oauth = OAuth(
            resource,
            issuer,
            issuer + "/introspect",
            "owner",
            "client",
            "synthetic",
        )
        claims = {
            "active": True,
            "iss": issuer,
            "sub": "owner",
            "aud": [resource],
            "exp": time.time() + 60,
            "scope": "garmin:read",
        }
        with patch("garmin_health_agent.mcp.oauth.requests.post") as post:
            post.return_value.status_code = 200
            self.assertEqual(oauth.status(""), 401)
            post.assert_not_called()
            for overrides, status in (
                (
                    {},
                    200,
                ),
                ({"active": False}, 401),
                ({"exp": 0}, 401),
                ({"iss": ""}, 401),
                (
                    {"sub": "other"},
                    401,
                ),
                ({"aud": []}, 401),
                ({"scope": "other"}, 403),
            ):
                post.return_value.json.return_value = {**claims, **overrides}
                self.assertEqual(oauth.status("Bearer synthetic"), status)
