import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linkedin_job_alert.cli import _cmd_jobs, _cmd_run, _normalize_argv, main
from linkedin_job_alert.models import (
    AgentReachConfig,
    AppConfig,
    AtsConfig,
    FilterConfig,
    JobListing,
    NotificationConfig,
    SearchProfile,
)
from linkedin_job_alert.notifier import send_macos_notification
from linkedin_job_alert.pipeline import CheckSummary, run_check_once
from linkedin_job_alert.state import StateStore


class _FakeClient:
    def __init__(self, jobs: list[JobListing], full_by_id: dict[str, tuple[str, float | None, str | None]] | None = None):
        self._jobs = jobs
        self._full_by_id = full_by_id or {}

    def search_linkedin_jobs(self, **kwargs):
        return list(self._jobs)

    def read_linkedin_job(self, url: str, **kwargs):
        for job in self._jobs:
            if job.url == url and job.job_id in self._full_by_id:
                desc, age_hours, posted_at = self._full_by_id[job.job_id]
                return JobListing(
                    job_id=job.job_id,
                    title=job.title,
                    company=job.company,
                    location=job.location,
                    url=job.url,
                    posted_at=posted_at,
                    posted_age_text="2h ago" if age_hours is not None else None,
                    age_hours=age_hours,
                    description=desc,
                )
        return None


class PipelineAndStateTests(unittest.TestCase):
    def _base_config(self, tmp: Path, resume_path: Path, *, notify_on_first_run: bool = True) -> AppConfig:
        return AppConfig(
            agent_reach=AgentReachConfig(enrich_full_jd=True, min_search_interval_seconds=0.0),
            searches=[SearchProfile(name="swe", query="Software Engineer Intern", location="Remote")],
            filters=FilterConfig(max_age_hours=24.0, include_unknown_age=False, job_types=["internship"]),
            notifications=NotificationConfig(
                macos_notification=False,
                digest_path=str(tmp / "alerts" / "latest_24h.md"),
                notify_on_first_run=notify_on_first_run,
            ),
            ats=AtsConfig(
                enabled=True,
                base_resume_path=str(resume_path),
                output_dir=str(tmp / "tailored"),
                mode="deterministic",
            ),
            db_path=str(tmp / "jobs.db"),
        )

    def test_end_to_end_enrichment_rescues_unknown_age_and_dedups(self) -> None:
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
            cfg = self._base_config(tmp, resume_path)
            job = JobListing(
                job_id="777888",
                title="Software Engineer Intern",
                company="Vercel",
                location="Remote",
                url="https://www.linkedin.com/jobs/view/777888",
                age_hours=None,
                description="Remote internship.",
            )
            fake_client = _FakeClient(
                [job],
                full_by_id={
                    "777888": (
                        "Remote Software Engineer Intern using Python, JavaScript, PostgreSQL, and Unit Testing.",
                        2.0,
                        "2026-12-14T18:00:00Z",
                    )
                },
            )
            store = StateStore(cfg.db_path)

            summary1 = run_check_once(cfg, client=fake_client, store=store, now=now)
            self.assertEqual(len(summary1.matched_24h_jobs), 1)
            self.assertEqual(len(summary1.new_jobs), 1)
            self.assertIn("777888", summary1.tailored_results)
            self.assertTrue((tmp / "alerts" / "latest_24h.md").is_file())

            summary2 = run_check_once(cfg, client=fake_client, store=store, now=now)
            self.assertEqual(len(summary2.matched_24h_jobs), 1)
            self.assertEqual(len(summary2.new_jobs), 0)
            self.assertEqual(len(store.get_recent_24h_jobs(max_age_hours=24.0)), 1)

    def test_first_run_suppressed_clears_new_jobs(self) -> None:
        now = datetime(2026, 12, 14, 20, 0, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            resume_path = tmp / "resume.md"
            resume_path.write_text("# Sam\nsam@example.com\n## Skills\nPython\n## Experience\nA\n## Education\nB\n")
            cfg = self._base_config(tmp, resume_path, notify_on_first_run=False)
            job = JobListing(
                job_id="999",
                title="Software Engineer Intern",
                company="Acme",
                location="Remote",
                url="https://www.linkedin.com/jobs/view/999",
                posted_at="2026-12-14T19:00:00Z",
                age_hours=1.0,
                description="Python internship.",
            )
            summary = run_check_once(cfg, client=_FakeClient([job]), store=StateStore(cfg.db_path), now=now)
            self.assertTrue(summary.first_run_suppressed)
            self.assertEqual(summary.new_jobs, [])

    def test_cached_jobs_command_reapplies_changed_filters(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            cfg_path = tmp / "config.json"
            db_path = tmp / "jobs.db"
            store = StateStore(db_path)
            store.upsert_job(
                JobListing(
                    job_id="1",
                    title="SWE Intern",
                    company="BlockedCo",
                    location="Remote",
                    url="https://www.linkedin.com/jobs/view/1",
                    posted_at=datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
                    age_hours=1.0,
                    description="Python intern",
                )
            )
            cfg_path.write_text(
                json.dumps({
                    "searches": [{"name": "swe", "query": "SWE Intern"}],
                    "filters": {"max_age_hours": 24, "exclude_companies": ["BlockedCo"]},
                    "state": {"db_path": str(db_path)},
                }),
                encoding="utf-8",
            )
            args = SimpleNamespace(config=str(cfg_path), live=False, json=True)
            with patch("builtins.print") as mock_print:
                rc = _cmd_jobs(args)
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(mock_print.call_args.args[0]), [])

    def test_watch_stops_on_fatal_agent_reach_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "config.json"
            cfg_path.write_text(json.dumps({"searches": [{"name": "swe", "query": "SWE"}]}), encoding="utf-8")
            args = SimpleNamespace(config=str(cfg_path), watch=True, every=1, dry_run=False, json=False)
            fatal = CheckSummary(errors=["swe: [NEED_LOGIN] Login required"], fatal_error_code="NEED_LOGIN")
            with patch("linkedin_job_alert.cli.run_check_once", return_value=fatal):
                rc = _cmd_run(args)
            self.assertEqual(rc, 1)

    def test_cli_defaults_to_run_and_tailor_accepts_file_positional(self) -> None:
        self.assertEqual(_normalize_argv([]), ["run"])
        self.assertEqual(_normalize_argv(["--watch", "--every", "60"]), ["run", "--watch", "--every", "60"])
        self.assertEqual(_normalize_argv(["--config", "c.json", "--dry-run"]), ["--config", "c.json", "run", "--dry-run"])
        self.assertEqual(_normalize_argv(["jobs", "--live"]), ["jobs", "--live"])

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            resume_path = tmp / "resume.md"
            resume_path.write_text("# Sam\nsam@example.com\n## Skills\nPostgres\n## Experience\nDev\n## Education\nBS\n")
            jd_path = tmp / "backend_intern.txt"
            jd_path.write_text("Looking for PostgreSQL and Python intern.")
            cfg_path = tmp / "config.json"
            cfg_path.write_text(json.dumps({
                "ats": {
                    "base_resume_path": str(resume_path),
                    "output_dir": str(tmp / "out"),
                    "mode": "deterministic",
                }
            }))
            rc = main(["--config", str(cfg_path), "tailor", str(jd_path)])
            self.assertEqual(rc, 0)
            self.assertTrue((tmp / "out").exists())

    def test_auto_init_creates_config_on_first_default_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            old_cwd = os.getcwd()
            try:
                os.chdir(tmpdir)
                with patch("linkedin_job_alert.cli.run_check_once", return_value=CheckSummary()):
                    rc = main(["--dry-run"])
                self.assertEqual(rc, 0)
                self.assertTrue(Path("config.json").is_file())
            finally:
                os.chdir(old_cwd)

    def test_macos_notification_invokes_osascript(self) -> None:
        with patch("linkedin_job_alert.notifier.sys.platform", "darwin"), patch(
            "linkedin_job_alert.notifier.subprocess.run",
            return_value=SimpleNamespace(returncode=0),
        ) as mock_run:
            ok = send_macos_notification("Title", 'Sub "quote"', "Line1\nLine2")
        self.assertTrue(ok)
        self.assertEqual(mock_run.call_args.args[0][0], "osascript")


if __name__ == "__main__":
    unittest.main()
