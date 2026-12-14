import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linkedin_job_alert.agent_reach_client import (
    AgentReachClient,
    AgentReachError,
    extract_job_id,
    normalize_item,
)


class AgentReachClientTests(unittest.TestCase):
    def test_extract_job_id(self) -> None:
        url = "https://www.linkedin.com/jobs/view/software-engineer-internship-at-palantir-4434151279?trk=foo"
        self.assertEqual(extract_job_id(url), "4434151279")

    def test_normalize_public_web_item(self) -> None:
        now = datetime(2026, 12, 14, 20, 0, 0, tzinfo=timezone.utc)
        item = {
            "title": "Software Engineer Intern at Acme AI — San Francisco, CA | LinkedIn Jobs",
            "url": "https://www.linkedin.com/jobs/view/software-engineer-intern-at-acme-ai-123456789",
            "published_at": "2026-12-14T15:00:00.000Z",
            "text": "# Software Engineer Intern\n\nAcme AI San Francisco, CA\n\n5 hours ago\n\nPython and FastAPI.",
            "raw": {"content_scope": "search_results"},
        }
        job = normalize_item(item, backend="public-web", search_profile="swe", now=now)
        self.assertEqual(job.job_id, "123456789")
        self.assertEqual(job.title, "Software Engineer Intern")
        self.assertEqual(job.company, "Acme AI")
        self.assertEqual(job.location, "San Francisco, CA")
        self.assertAlmostEqual(job.age_hours, 5.0)

    def test_search_linkedin_jobs_parses_json_and_errors(self) -> None:
        client = AgentReachClient(min_search_interval_seconds=0.0)
        ok_payload = json.dumps({
            "schema_version": 1,
            "ok": True,
            "backend": "opencli",
            "items": [
                {
                    "title": "ML Intern",
                    "url": "https://www.linkedin.com/jobs/view/987654321",
                    "published_at": None,
                    "text": "2 hours ago\nBuild PyTorch models.",
                    "raw": {"company": "OpenAI", "location": "Remote"},
                }
            ],
        })
        with patch.object(client, "_run", return_value=ok_payload):
            jobs = client.search_linkedin_jobs(query="ML Intern", location="Remote", limit=5)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].company, "OpenAI")
        self.assertEqual(jobs[0].location, "Remote")
        self.assertAlmostEqual(jobs[0].age_hours, 2.0)

        err_payload = json.dumps({
            "schema_version": 1,
            "ok": False,
            "error": {
                "code": "NEED_LOGIN",
                "message": "Login required",
                "hint": "agent-reach login linkedin",
            },
        })
        with patch.object(client, "_run", return_value=err_payload):
            with self.assertRaises(AgentReachError) as ctx:
                client.search_linkedin_jobs(query="ML Intern")
        self.assertEqual(ctx.exception.code, "NEED_LOGIN")


if __name__ == "__main__":
    unittest.main()
