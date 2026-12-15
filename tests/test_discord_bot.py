import asyncio
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linkedin_job_alert.discord_bot import DiscordBotRunner
from linkedin_job_alert.models import JobListing
from linkedin_job_alert.notifier import (
    DiscordDeliveryError,
    build_control_panel_payload,
    build_job_components,
    discord_multipart_request,
)
from linkedin_job_alert.pipeline import CheckSummary
from linkedin_job_alert.state import StateStore


class DiscordBotTests(unittest.TestCase):
    def test_component_builders_stay_within_discord_limits(self) -> None:
        panel = build_control_panel_payload(watching=True, interval_seconds=1800)
        buttons = panel["components"][0]["components"]
        self.assertEqual(len(buttons), 5)
        self.assertTrue(any("ON (30m)" in b["label"] for b in buttons))

        job = JobListing(
            job_id="4434",
            title="Software Engineer Intern",
            company="VeryLongCompany" * 10,
            location="Remote",
            url="https://www.linkedin.com/jobs/view/4434",
        )
        rows = build_job_components([job])
        self.assertEqual(len(rows), 2)
        self.assertLessEqual(len(rows[0]["components"][0]["label"]), 80)
        self.assertEqual(rows[1]["components"][0]["style"], 5)

    def test_button_and_modal_interactions(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            resume_path = tmp / "resume.md"
            resume_path.write_text(
                "# Sam\nsam@example.com\n\n## Skills\nPostgres\n\n## Experience\nDev\n\n## Education\nBS\n",
                encoding="utf-8",
            )
            db_path = tmp / "jobs.db"
            cfg_path = tmp / "config.json"
            cfg_path.write_text(
                json.dumps({
                    "searches": [{"name": "swe", "query": "SWE Intern", "location": "Remote"}],
                    "filters": {"max_age_hours": 24, "job_types": ["internship"]},
                    "notifications": {"discord_channel_id": "111222"},
                    "ats": {"base_resume_path": str(resume_path), "output_dir": str(tmp / "out"), "mode": "deterministic"},
                    "state": {"db_path": str(db_path)},
                }),
                encoding="utf-8",
            )
            store = StateStore(db_path)
            store.upsert_job(
                JobListing(
                    job_id="55",
                    title="SWE Intern",
                    company="Stripe",
                    location="Remote",
                    url="https://www.linkedin.com/jobs/view/55",
                    description="Looking for PostgreSQL and Python intern.",
                    age_hours=1.0,
                )
            )

            runner = DiscordBotRunner(cfg_path)
            runner._callback = AsyncMock()
            runner._edit_original = AsyncMock()

            async def _run_all() -> None:
                # 1. Toggle Auto-Watch button -> updates panel message (type 7)
                with patch.object(runner, "_ensure_watch_task"):
                    await runner.handle_interaction({
                        "type": 3,
                        "id": "i1",
                        "token": "t1",
                        "application_id": "app1",
                        "data": {"custom_id": "lja:toggle_watch"},
                    })
                self.assertTrue(runner.watching)
                self.assertEqual(runner._callback.call_args.args[2]["type"], 7)

                # 2. Check Now button -> defers (type 5) & edits @original
                with patch("linkedin_job_alert.discord_bot.run_check_once", return_value=CheckSummary(fetched_count=3)):
                    await runner.handle_interaction({
                        "type": 3,
                        "id": "i2",
                        "token": "t2",
                        "application_id": "app1",
                        "data": {"custom_id": "lja:check"},
                    })
                self.assertIn("Checked **3**", runner._edit_original.call_args.args[2]["content"])

                # 3. Per-job ATS Resume button -> tailors & attaches 3 files, then reuses cached dir on 2nd click
                await runner.handle_interaction({
                    "type": 3,
                    "id": "i3",
                    "token": "t3",
                    "application_id": "app1",
                    "data": {"custom_id": "lja:tailor:55"},
                })
                files = runner._edit_original.call_args.kwargs["files"]
                self.assertEqual(len(files), 3)
                self.assertTrue(any(f.endswith("resume_ats.md") for f in files))

                with patch("linkedin_job_alert.discord_bot.tailor_resume") as mock_tailor:
                    await runner.handle_interaction({
                        "type": 3,
                        "id": "i3b",
                        "token": "t3b",
                        "application_id": "app1",
                        "data": {"custom_id": "lja:tailor:55"},
                    })
                self.assertFalse(mock_tailor.called)

                # 3c. Clicking Filters & Tailor modals omits empty "value" fields
                await runner.handle_interaction({
                    "type": 3,
                    "id": "i3c",
                    "token": "t3c",
                    "application_id": "app1",
                    "data": {"custom_id": "lja:filters_modal"},
                })
                modal_payload = runner._callback.call_args.args[2]
                self.assertEqual(modal_payload["type"], 9)
                work_modes_field = modal_payload["data"]["components"][3]["components"][0]
                self.assertNotIn("value", work_modes_field)

                await runner.handle_interaction({
                    "type": 3,
                    "id": "i3d",
                    "token": "t3d",
                    "application_id": "app1",
                    "data": {"custom_id": "lja:tailor_modal"},
                })
                self.assertEqual(runner._callback.call_args.args[2]["type"], 9)

                # 4. Filters modal submit -> updates config.json & replies (type 4)
                await runner.handle_interaction({
                    "type": 5,
                    "id": "i4",
                    "token": "t4",
                    "application_id": "app1",
                    "data": {
                        "custom_id": "lja:filters_submit",
                        "components": [
                            {"components": [{"custom_id": "query", "value": "ML Intern"}]},
                            {"components": [{"custom_id": "location", "value": "Seattle"}]},
                            {"components": [{"custom_id": "job_types", "value": "internship"}]},
                            {"components": [{"custom_id": "work_modes", "value": "remote, hybrid"}]},
                            {"components": [{"custom_id": "any_keywords", "value": "PyTorch, Python"}]},
                        ],
                    },
                })
                saved = json.loads(cfg_path.read_text(encoding="utf-8"))
                self.assertEqual(saved["searches"][0]["query"], "ML Intern")
                self.assertEqual(saved["filters"]["work_modes"], ["remote", "hybrid"])

                # 5. Tailor modal submit -> tailors pasted JD & uploads files
                await runner.handle_interaction({
                    "type": 5,
                    "id": "i5",
                    "token": "t5",
                    "application_id": "app1",
                    "data": {
                        "custom_id": "lja:tailor_submit",
                        "components": [{"components": [{"custom_id": "target", "value": "Backend Intern using PostgreSQL"}]}],
                    },
                })
                self.assertEqual(len(runner._edit_original.call_args.kwargs["files"]), 3)

            asyncio.run(_run_all())

    def test_multipart_request_sets_attachments_and_catches_network_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            f1 = tmp / "resume_ats.md"
            f2 = tmp / "ats_report.md"
            f1.write_text("# Resume", encoding="utf-8")
            f2.write_text("# Report", encoding="utf-8")
            missing = tmp / "missing.txt"

            captured = {}

            class _Resp:
                def read(self): return b'{"id": "99"}'
                def __enter__(self): return self
                def __exit__(self, *a): return False

            def _fake_urlopen(req, timeout=20):
                captured["body"] = req.data
                return _Resp()

            with patch("linkedin_job_alert.notifier.urllib.request.urlopen", side_effect=_fake_urlopen):
                out = discord_multipart_request(
                    "https://discord.com/api/v10/webhooks/a/b/messages/@original",
                    payload={"content": "Ready"},
                    file_paths=[missing, f1, f2],
                )
            self.assertEqual(out["id"], "99")
            body = captured["body"]
            self.assertIn(b'"attachments": [{"id": 0, "filename": "resume_ats.md"}, {"id": 1, "filename": "ats_report.md"}]', body)
            self.assertIn(b'name="files[0]"; filename="resume_ats.md"', body)
            self.assertIn(b'name="files[1]"; filename="ats_report.md"', body)

            with patch(
                "linkedin_job_alert.notifier.urllib.request.urlopen",
                side_effect=urllib.error.URLError("timeout"),
            ):
                with self.assertRaises(DiscordDeliveryError):
                    discord_multipart_request(
                        "https://discord.com/api/v10/webhooks/a/b/messages/@original",
                        payload={"content": "Ready"},
                        file_paths=[f1],
                    )


if __name__ == "__main__":
    unittest.main()
