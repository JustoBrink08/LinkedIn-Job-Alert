import http.client
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linkedin_job_alert.agent_reach_client import AgentReachClient, AgentReachError
from linkedin_job_alert.cli import _cmd_jobs, _cmd_run, _normalize_argv, main
from linkedin_job_alert.config import load_config
from linkedin_job_alert.models import (
    AgentReachConfig,
    AppConfig,
    AtsConfig,
    FilterConfig,
    JobListing,
    NotificationConfig,
    SearchProfile,
)
from linkedin_job_alert.notifier import dispatch_notifications, send_discord_bot_notification
from linkedin_job_alert.pipeline import CheckSummary, run_check_once
from linkedin_job_alert.state import StateStore


class _FakeClient:
    def __init__(self, jobs: list[JobListing], full_by_id: dict[str, tuple[str, float | None, str | None]] | None = None):
        self._jobs = jobs
        self._full_by_id = full_by_id or {}
        self.read_calls = 0

    def search_linkedin_jobs(self, **kwargs):
        return [JobListing(**vars(j)) for j in self._jobs]

    def read_linkedin_job(self, url: str, **kwargs):
        self.read_calls += 1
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
            filters=FilterConfig(
                max_age_hours=24.0,
                include_unknown_age=False,
                job_types=["internship"],
                any_keywords=["Python"],
            ),
            notifications=NotificationConfig(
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

    def test_enrichment_rescues_short_dateless_snippet_and_run2_keeps_it(self) -> None:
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
            # Search snippet lacks BOTH date (age_hours=None) AND keyword "Python".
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
                        datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
                    )
                },
            )
            store = StateStore(cfg.db_path)

            summary1 = run_check_once(cfg, client=fake_client, store=store, now=now)
            self.assertEqual(fake_client.read_calls, 1)
            self.assertEqual(len(summary1.matched_24h_jobs), 1)
            self.assertEqual(len(summary1.new_jobs), 1)
            self.assertIn("777888", summary1.tailored_results)
            self.assertTrue((tmp / "alerts" / "latest_24h.md").is_file())

            # Run 2: skips read_linkedin_job, merges DB fields, and keeps the job in matched_24h_jobs.
            summary2 = run_check_once(cfg, client=fake_client, store=store, now=now)
            self.assertEqual(fake_client.read_calls, 1)
            self.assertEqual(len(summary2.matched_24h_jobs), 1)
            self.assertEqual(len(summary2.new_jobs), 0)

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

    def test_cached_and_live_jobs_commands(self) -> None:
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
                    job_type="internship",
                    work_mode="remote",
                    experience_level="internship",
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
            with patch("builtins.print") as mock_print:
                rc = _cmd_jobs(SimpleNamespace(config=str(cfg_path), live=False, json=True))
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(mock_print.call_args.args[0]), [])

            live_job = JobListing(
                job_id="2",
                title="SWE Intern",
                company="OpenCo",
                location="Remote",
                url="https://www.linkedin.com/jobs/view/2",
                posted_at="2026-12-14T19:00:00Z",
                age_hours=1.0,
                description="Python intern",
            )
            with patch("linkedin_job_alert.cli.client_from_config", return_value=_FakeClient([live_job])), patch(
                "builtins.print"
            ) as mock_print2:
                rc2 = main(["jobs", "--live", "--json", "--config", str(cfg_path)])
            self.assertEqual(rc2, 0)
            self.assertEqual(len(json.loads(mock_print2.call_args.args[0])), 1)

    def test_watch_stops_on_fatal_agent_reach_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "config.json"
            cfg_path.write_text(json.dumps({"searches": [{"name": "swe", "query": "SWE"}]}), encoding="utf-8")
            args = SimpleNamespace(config=str(cfg_path), watch=True, every=1, dry_run=False, json=False)
            fatal = CheckSummary(errors=["swe: [NEED_LOGIN] Login required"], fatal_error_code="NEED_LOGIN")
            with patch("linkedin_job_alert.cli.run_check_once", return_value=fatal):
                rc = _cmd_run(args)
            self.assertEqual(rc, 1)

    def test_config_flag_works_in_any_position_and_tailor_handles_url_and_collisions(self) -> None:
        self.assertEqual(_normalize_argv(["--watch", "--config", "c.json"]), ["run", "--watch", "--config", "c.json"])
        self.assertEqual(_normalize_argv(["jobs", "--config", "c.json"]), ["jobs", "--config", "c.json"])

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            resume_path = tmp / "resume.md"
            resume_path.write_text("# Sam\nsam@example.com\n## Skills\nPostgres\n## Experience\nDev\n## Education\nBS\n")
            dir_a = tmp / "a"
            dir_b = tmp / "b"
            dir_a.mkdir()
            dir_b.mkdir()
            jd_a = dir_a / "jd.txt"
            jd_b = dir_b / "jd.txt"
            jd_a.write_text("Looking for PostgreSQL.")
            jd_b.write_text("Looking for Python.")
            cfg_path = tmp / "config.json"
            cfg_path.write_text(json.dumps({
                "ats": {
                    "base_resume_path": str(resume_path),
                    "output_dir": str(tmp / "out"),
                    "mode": "deterministic",
                }
            }))

            self.assertEqual(main(["tailor", str(jd_a), "--config", str(cfg_path)]), 0)
            self.assertEqual(main(["tailor", str(jd_b), "--config", str(cfg_path)]), 0)
            self.assertEqual(len(list((tmp / "out").iterdir())), 2)

            url_job = JobListing(
                job_id="123",
                title="SWE Intern",
                company="Stripe",
                location="Remote",
                url="https://www.linkedin.com/jobs/view/123",
                description="Python and PostgreSQL.",
            )
            with patch("linkedin_job_alert.cli.client_from_config") as mock_factory:
                mock_factory.return_value.read_linkedin_job.return_value = url_job
                self.assertEqual(main(["tailor", url_job.url, "--config", str(cfg_path)]), 0)
            self.assertTrue(any("stripe_swe-intern_123" in p.name for p in (tmp / "out").iterdir()))

            # Missing resume returns exit code 2 instead of crashing.
            self.assertEqual(main(["tailor", str(jd_a), "--resume", str(tmp / "missing.md"), "--config", str(cfg_path)]), 2)

            # AgentReachError on URL returns exit code 1 instead of crashing.
            with patch("linkedin_job_alert.cli.client_from_config") as mock_err_factory:
                mock_err_factory.return_value.read_linkedin_job.side_effect = AgentReachError("NEED_LOGIN", "Login needed")
                self.assertEqual(main(["tailor", "https://www.linkedin.com/jobs/view/999", "--config", str(cfg_path)]), 1)

    def test_missing_resume_with_zero_matches_exits_zero_and_run2_keeps_raw_job_type(self) -> None:
        now = datetime(2026, 12, 14, 20, 0, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            cfg_path = tmp / "config.json"
            cfg_path.write_text(json.dumps({
                "searches": [{"name": "swe", "query": "SWE"}],
                "filters": {"max_age_hours": 24, "job_types": ["internship"]},
                "ats": {"base_resume_path": str(tmp / "missing_resume.md"), "auto_tailor_new_jobs": True},
                "state": {"db_path": str(tmp / "jobs.db")},
                "notifications": {"digest_path": str(tmp / "digest.md")},
            }))
            with patch("linkedin_job_alert.cli.run_check_once", wraps=run_check_once), patch(
                "linkedin_job_alert.pipeline.client_from_config", return_value=_FakeClient([])
            ):
                self.assertEqual(main(["--config", str(cfg_path)]), 0)

            # Run 1 gets raw employment_type from read_linkedin_job; Run 2 keeps it via DB raw restore.
            cfg = self._base_config(tmp, tmp / "missing_resume.md")
            snippet = JobListing(
                job_id="55",
                title="Software Engineer",
                company="Acme",
                location="Remote",
                url="https://www.linkedin.com/jobs/view/55",
                posted_at="2026-12-14T18:00:00Z",
                age_hours=2.0,
                description="Remote Python.",
            )

            class _RawClient(_FakeClient):
                def read_linkedin_job(self, url: str, **kwargs):
                    self.read_calls += 1
                    return JobListing(
                        job_id="55",
                        title="Software Engineer",
                        company="Acme",
                        location="Remote",
                        url=url,
                        posted_at="2026-12-14T18:00:00Z",
                        age_hours=2.0,
                        description="Remote Python role.",
                        raw={"employment_type": "internship"},
                    )

            rc_client = _RawClient([snippet])
            store = StateStore(cfg.db_path)
            s1 = run_check_once(cfg, client=rc_client, store=store, now=now)
            self.assertEqual(len(s1.matched_24h_jobs), 1)
            s2 = run_check_once(cfg, client=rc_client, store=store, now=now)
            self.assertEqual(rc_client.read_calls, 1)
            self.assertEqual(len(s2.matched_24h_jobs), 1)

    def test_auto_init_creates_nonempty_config_and_resume_outside_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            old_cwd = os.getcwd()
            try:
                os.chdir(tmpdir)
                with patch("linkedin_job_alert.cli.run_check_once", return_value=CheckSummary()):
                    rc = main(["--dry-run"])
                self.assertEqual(rc, 0)
                cfg_data = json.loads(Path("config.json").read_text(encoding="utf-8"))
                self.assertTrue(cfg_data.get("searches"))
                self.assertTrue(Path("resume.md").is_file())
            finally:
                os.chdir(old_cwd)

    def test_client_paces_reads_and_pipeline_stops_enriching_on_rate_limit(self) -> None:
        client = AgentReachClient(min_search_interval_seconds=0.5)
        with patch.object(client, "_run_json", return_value={"ok": True, "items": []}), patch(
            "linkedin_job_alert.agent_reach_client.time.sleep"
        ) as mock_sleep:
            client.search_linkedin_jobs(query="SWE")
            client.read_linkedin_job("https://www.linkedin.com/jobs/view/1")
            self.assertTrue(mock_sleep.called)

        # Stops enriching on RATE_LIMITED
        class _RateLimitedClient(_FakeClient):
            def read_linkedin_job(self, url: str, **kwargs):
                self.read_calls += 1
                raise AgentReachError("RATE_LIMITED", "Too many requests")

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            resume_path = tmp / "resume.md"
            resume_path.write_text("# S\ns@e.com\n## Skills\nPython\n## Experience\nA\n## Education\nB\n")
            cfg = self._base_config(tmp, resume_path)
            jobs = [
                JobListing(job_id="1", title="SWE Intern", company="A", location="R", url="https://linkedin.com/jobs/view/1", age_hours=None),
                JobListing(job_id="2", title="SWE Intern", company="B", location="R", url="https://linkedin.com/jobs/view/2", age_hours=None),
            ]
            rl_client = _RateLimitedClient(jobs)
            summary = run_check_once(cfg, client=rl_client, store=StateStore(cfg.db_path))
            self.assertEqual(rl_client.read_calls, 1)
            self.assertEqual(summary.fatal_error_code, "RATE_LIMITED")

    def test_discord_bot_notification_chunks_5_clamps_retries_429_and_surfaces_403(self) -> None:
        jobs = [
            JobListing(
                job_id=str(i),
                title=f"SWE Intern {i}",
                company="Acme",
                location="X" * 1500 if i == 0 else "Remote",
                url=f"https://www.linkedin.com/jobs/view/{i}",
                posted_age_text="1h ago",
                job_type="internship",
                work_mode="remote",
                match_score=90.0,
            )
            for i in range(7)
        ]

        captured_bodies = []
        attempts = {"count": 0}

        class _FakeResp:
            status = 200
            def read(self): return b'{"id": "1"}'
            def __enter__(self): return self
            def __exit__(self, *args): return False

        def _fake_urlopen(req, timeout=15):
            attempts["count"] += 1
            self.assertEqual(req.get_header("Authorization"), "Bot test-secret-token")
            self.assertIn("/channels/123456/messages", req.full_url)
            if attempts["count"] == 1:
                raise urllib.error.HTTPError(
                    req.full_url,
                    429,
                    "Too Many Requests",
                    {"Retry-After": "0.1"},
                    io.BytesIO(b'{"message": "You are being rate limited.", "retry_after": 0.1}'),
                )
            captured_bodies.append(json.loads(req.data.decode("utf-8")))
            return _FakeResp()

        with patch("linkedin_job_alert.notifier.urllib.request.urlopen", side_effect=_fake_urlopen), patch(
            "linkedin_job_alert.notifier.time.sleep"
        ):
            ok = send_discord_bot_notification(
                channel_id="123456",
                bot_token="test-secret-token",
                new_jobs=jobs,
                chunk_delay_seconds=0.0,
            )
        self.assertTrue(ok)
        self.assertEqual(len(captured_bodies), 2)
        self.assertEqual(len(captured_bodies[0]["embeds"]), 5)
        self.assertEqual(len(captured_bodies[1]["embeds"]), 2)
        self.assertLessEqual(len(captured_bodies[0]["embeds"][0]["fields"][0]["value"]), 1024)

        with tempfile.TemporaryDirectory() as tmpdir, patch.dict(os.environ, {}, clear=True):
            cfg = NotificationConfig(
                discord_channel_id="123456",
                discord_token_env="DISCORD_BOT_TOKEN",
                digest_path=str(Path(tmpdir) / "digest.md"),
            )
            res = dispatch_notifications(new_jobs=jobs[:1], all_24h_jobs=jobs[:1], config=cfg)
            self.assertIn("DISCORD_BOT_TOKEN is not set", str(res["discord"]))
            self.assertTrue(res.get("discord_permanent_error"))

            # HTTP 403 surfaces Discord JSON message and sets discord_permanent_error=True
            err_403 = urllib.error.HTTPError(
                "https://discord.com/api/v10/channels/123456/messages",
                403,
                "Forbidden",
                {},
                io.BytesIO(b'{"message": "Missing Access"}'),
            )
            with patch.dict(os.environ, {"DISCORD_BOT_TOKEN": "tok"}), patch(
                "linkedin_job_alert.notifier.urllib.request.urlopen",
                side_effect=err_403,
            ):
                res403 = dispatch_notifications(new_jobs=jobs[:1], all_24h_jobs=jobs[:1], config=cfg)
            self.assertIn("Missing Access", str(res403["discord"]))
            self.assertTrue(res403.get("discord_permanent_error"))

            # Transient HTTPException (e.g. RemoteDisconnected) does not crash or mark permanent
            with patch.dict(os.environ, {"DISCORD_BOT_TOKEN": "tok"}), patch(
                "linkedin_job_alert.notifier.urllib.request.urlopen",
                side_effect=http.client.RemoteDisconnected("closed"),
            ):
                res_drop = dispatch_notifications(new_jobs=jobs[:1], all_24h_jobs=jobs[:1], config=cfg)
            self.assertIn("error:", str(res_drop["discord"]))
            self.assertFalse(res_drop.get("discord_permanent_error", False))

    def test_failed_discord_delivery_does_not_mark_notified_and_retries_next_run(self) -> None:
        now = datetime(2026, 12, 14, 20, 0, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            resume_path = tmp / "resume.md"
            resume_path.write_text("# Sam\nsam@example.com\n## Skills\nPython\n## Experience\nA\n## Education\nB\n")
            cfg = self._base_config(tmp, resume_path)
            cfg.notifications.discord_channel_id = "999888"
            job = JobListing(
                job_id="42",
                title="Software Engineer Intern",
                company="Acme",
                location="Remote",
                url="https://www.linkedin.com/jobs/view/42",
                posted_at="2026-12-14T19:00:00Z",
                age_hours=1.0,
                description="Python internship.",
            )
            store = StateStore(cfg.db_path)

            # First run: token missing -> Discord fails -> job stays un-notified in DB, watch stops!
            with patch.dict(os.environ, {}, clear=True):
                s1 = run_check_once(cfg, client=_FakeClient([job]), store=store, now=now)
            self.assertEqual(s1.fatal_error_code, "DISCORD_AUTH")
            self.assertEqual(store.get_notified_jobs_map(), {})

            # One-shot CLI exits 1 on DISCORD_AUTH; watch also stops on DISCORD_AUTH.
            cfg_path = tmp / "config.json"
            cfg_path.write_text(json.dumps({"searches": [{"name": "swe", "query": "SWE"}]}))
            with patch("linkedin_job_alert.cli.run_check_once", return_value=s1):
                self.assertEqual(main(["--config", str(cfg_path)]), 1)
                rc = _cmd_run(SimpleNamespace(config=str(cfg_path), watch=True, every=1, dry_run=False, json=False))
            self.assertEqual(rc, 1)

            # Second run: token set via .env -> retries Discord delivery and marks notified!
            (tmp / ".env").write_text("DISCORD_BOT_TOKEN=env-bot-token\n", encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True):
                load_config(cfg_path)
                with patch("linkedin_job_alert.notifier.send_discord_bot_notification", return_value=True) as mock_send:
                    s2 = run_check_once(cfg, client=_FakeClient([job]), store=store, now=now)
                self.assertEqual(mock_send.call_args.kwargs["bot_token"], "env-bot-token")
            self.assertEqual(len(s2.new_jobs), 1)
            self.assertIn("42", store.get_notified_jobs_map())


if __name__ == "__main__":
    unittest.main()
