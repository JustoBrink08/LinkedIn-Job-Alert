import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linkedin_job_alert.models import (
    AgentReachConfig,
    AppConfig,
    AtsConfig,
    FilterConfig,
    JobListing,
    NotificationConfig,
    SearchProfile,
)
from linkedin_job_alert.pipeline import run_check_once
from linkedin_job_alert.state import StateStore


class _FakeClient:
    def __init__(self, jobs: list[JobListing], full_desc: str = ""):
        self._jobs = jobs
        self._full_desc = full_desc

    def search_linkedin_jobs(self, **kwargs):
        return list(self._jobs)

    def read_linkedin_job(self, url: str, **kwargs):
        for job in self._jobs:
            if job.url == url and self._full_desc:
                return JobListing(
                    job_id=job.job_id,
                    title=job.title,
                    company=job.company,
                    location=job.location,
                    url=job.url,
                    posted_at=job.posted_at,
                    posted_age_text=job.posted_age_text,
                    age_hours=job.age_hours,
                    description=self._full_desc,
                )
        return None


class PipelineAndStateTests(unittest.TestCase):
    def test_end_to_end_check_dedup_digest_and_tailor(self) -> None:
        now = datetime(2026, 12, 14, 20, 0, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            resume_path = tmp / "resume.md"
            resume_path.write_text(
                "# Sam Lee\nsam@example.com\n\n## Summary\nBackend intern.\n\n"
                "## Skills\nPython, Postgres, JS, Unit test\n\n"
                "## Experience\nBuilt REST services.\n\n## Education\nB.S. CS\n",
                encoding="utf-8",
            )
            cfg = AppConfig(
                agent_reach=AgentReachConfig(enrich_full_jd=True, min_search_interval_seconds=0.0),
                searches=[SearchProfile(name="swe", query="Software Engineer Intern", location="Remote")],
                filters=FilterConfig(max_age_hours=24.0, job_types=["internship"]),
                notifications=NotificationConfig(
                    macos_notification=False,
                    digest_path=str(tmp / "alerts" / "latest_24h.md"),
                ),
                ats=AtsConfig(
                    enabled=True,
                    base_resume_path=str(resume_path),
                    output_dir=str(tmp / "tailored"),
                    mode="deterministic",
                ),
                db_path=str(tmp / "jobs.db"),
            )
            job = JobListing(
                job_id="777888",
                title="Software Engineer Intern",
                company="Vercel",
                location="Remote",
                url="https://www.linkedin.com/jobs/view/777888",
                posted_at="2026-12-14T18:00:00Z",
                posted_age_text="2h ago",
                age_hours=2.0,
                description="Remote internship.",
            )
            fake_client = _FakeClient(
                [job],
                full_desc="Remote Software Engineer Intern using Python, JavaScript, PostgreSQL, and Unit Testing.",
            )
            store = StateStore(cfg.db_path)

            # First run: job is new, tailored, and written to digest.
            with patch("linkedin_job_alert.pipeline.dispatch_notifications", wraps=__import__("linkedin_job_alert.notifier", fromlist=["dispatch_notifications"]).dispatch_notifications) as mock_notify:
                summary1 = run_check_once(cfg, client=fake_client, store=store, now=now)
                self.assertEqual(len(summary1.matched_24h_jobs), 1)
                self.assertEqual(len(summary1.new_jobs), 1)
                self.assertIn("777888", summary1.tailored_results)
                self.assertTrue((tmp / "alerts" / "latest_24h.md").is_file())
                self.assertEqual(len(mock_notify.call_args.kwargs["new_jobs"]), 1)

            # Second run: same job is still in 24h list, but NOT re-notified.
            with patch("linkedin_job_alert.pipeline.dispatch_notifications", wraps=__import__("linkedin_job_alert.notifier", fromlist=["dispatch_notifications"]).dispatch_notifications) as mock_notify2:
                summary2 = run_check_once(cfg, client=fake_client, store=store, now=now)
                self.assertEqual(len(summary2.matched_24h_jobs), 1)
                self.assertEqual(len(summary2.new_jobs), 0)
                self.assertEqual(mock_notify2.call_args.kwargs["new_jobs"], [])

            self.assertEqual(len(store.get_recent_24h_jobs(max_age_hours=24.0)), 1)


if __name__ == "__main__":
    unittest.main()
