import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linkedin_job_alert.models import JobListing
from linkedin_job_alert.recency import extract_recency, is_within_window


class RecencyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = datetime(2026, 12, 14, 20, 0, 0, tzinfo=timezone.utc)

    def test_iso_timestamp_within_24h(self) -> None:
        posted_at, age_hours, age_text = extract_recency(
            published_at="2026-12-14T14:00:00.123456Z",
            now=self.now,
        )
        # Microseconds stripped for consistent string comparison
        self.assertEqual(posted_at, "2026-12-14T14:00:00Z")
        self.assertAlmostEqual(age_hours, 6.0)
        self.assertEqual(age_text, "6h ago")

    def test_date_only_string_prefers_relative_text_or_end_of_day(self) -> None:
        now_evening = datetime(2026, 12, 15, 2, 0, 0, tzinfo=timezone.utc)
        # Date-only string without relative text uses 23:59:59 UTC (within 24h)
        posted_at, age_hours, _ = extract_recency(published_at="2026-12-14", now=now_evening)
        self.assertEqual(posted_at, "2026-12-14T23:59:59Z")
        self.assertLess(age_hours, 24.0)

        # If relative text is also present, prefer relative text over date-only string
        _, age_rel, _ = extract_recency(
            published_at="2026-12-14",
            text="# Role\n\n3 hours ago",
            now=now_evening,
        )
        self.assertAlmostEqual(age_rel, 3.0)

    def test_relative_text_in_job_header(self) -> None:
        text = "# Software Engineer Intern\n\nAcme Corp\n\nReposted 4 hours ago\n\nBuild things."
        posted_at, age_hours, age_text = extract_recency(published_at=None, text=text, now=self.now)
        self.assertIsNotNone(posted_at)
        self.assertAlmostEqual(age_hours, 4.0)
        self.assertIn("4 hours ago", age_text)

    def test_older_than_24h_excluded(self) -> None:
        _, age_hours, _ = extract_recency(
            published_at=None,
            text="# SWE Intern\n\n3 days ago",
            now=self.now,
        )
        listing = JobListing(
            job_id="1",
            title="SWE Intern",
            company="Acme",
            location="SF",
            url="https://linkedin.com/jobs/view/1",
            age_hours=age_hours,
        )
        self.assertFalse(is_within_window(listing, max_age_hours=24.0))

    def test_unknown_age_policy(self) -> None:
        listing = JobListing(
            job_id="2",
            title="SWE Intern",
            company="Acme",
            location="SF",
            url="https://linkedin.com/jobs/view/2",
            age_hours=None,
        )
        self.assertFalse(is_within_window(listing, max_age_hours=24.0, include_unknown_age=False))
        self.assertTrue(is_within_window(listing, max_age_hours=24.0, include_unknown_age=True))

    def test_chinese_relative_time(self) -> None:
        _, age_hours, _ = extract_recency(text="# 实习\n\n5小时前", now=self.now)
        self.assertAlmostEqual(age_hours, 5.0)


if __name__ == "__main__":
    unittest.main()
