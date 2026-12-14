import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linkedin_job_alert.ats_tailor import (
    audit_ats_compliance,
    extract_jd_keywords,
    read_resume_text,
    tailor_resume,
)
from linkedin_job_alert.models import AtsConfig, JobListing


class AtsTailorTests(unittest.TestCase):
    def test_deterministic_tailoring_upgrades_synonyms_and_writes_files(self) -> None:
        base_resume = """# Taylor Swift
Seattle, WA | taylor@example.com | github.com/taylor

## Summary
CS student experienced in backend web services.

## Skills
- Languages: Python, JS
- Databases: Postgres
- Practices: OOP, Unit test, CI CD

## Education
B.S. in Computer Science

## Experience
### Backend Intern — CloudCorp
- Built REST API services using Python and Postgres.
"""
        job = JobListing(
            job_id="555001",
            title="Software Engineer Intern",
            company="DataScale",
            location="Seattle, WA",
            url="https://www.linkedin.com/jobs/view/555001",
            description="""
Required Qualifications:
- Strong proficiency in Python, JavaScript, and PostgreSQL.
- Experience with REST APIs, Object-Oriented Design, Unit Testing, CI/CD, and Kubernetes.
""",
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = AtsConfig(
                enabled=True,
                output_dir=tmpdir,
                mode="deterministic",
                max_keywords_to_add=10,
            )
            result = tailor_resume(base_resume, job, cfg, write_files=True)

            self.assertGreater(result.match_score_after, result.match_score_before)
            self.assertIn("PostgreSQL", result.added_or_upgraded_keywords)
            self.assertIn("JavaScript", result.added_or_upgraded_keywords)
            self.assertIn("Kubernetes", result.missing_jd_keywords)
            self.assertTrue(result.audit.passed)
            self.assertTrue(Path(result.output_dir, "resume_ats.md").is_file())
            self.assertTrue(Path(result.output_dir, "resume_ats.txt").is_file())
            self.assertTrue(Path(result.output_dir, "ats_report.md").is_file())

    def test_ats_audit_flags_tables_and_emojis(self) -> None:
        bad_resume = "# Name\n\n| Skill | Level |\n| --- | --- |\n| Python | High |\n\n🚀 Fast coder\n"
        audit = audit_ats_compliance(bad_resume)
        self.assertFalse(audit.passed)
        self.assertGreaterEqual(len(audit.issues), 2)

    def test_extract_jd_keywords_ranks_required_skills(self) -> None:
        jd = "We use Python and Docker. Required: PyTorch, FastAPI, PostgreSQL, REST APIs, CUDA."
        kws = extract_jd_keywords(jd)
        self.assertIn("PyTorch", kws)
        self.assertIn("FastAPI", kws)
        self.assertIn("CUDA", kws)

    def test_read_resume_text_rejects_unsupported_format(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            pdf = Path(tmpdir) / "resume.pdf"
            pdf.write_text("dummy", encoding="utf-8")
            with self.assertRaises(ValueError):
                read_resume_text(pdf)

    def test_gemini_mode_raises_on_failure_and_auto_notes_fallback(self) -> None:
        base_resume = "# Name\nname@example.com\n\n## Skills\nPython\n\n## Experience\nDev\n\n## Education\nBS\n"
        job = JobListing(job_id="1", title="SWE Intern", company="Co", location="SF", url="", description="Python SQL")
        with patch("linkedin_job_alert.ats_tailor._tailor_with_gemini", return_value=(None, "quota exceeded")):
            with self.assertRaises(RuntimeError):
                tailor_resume(base_resume, job, AtsConfig(mode="gemini"), write_files=False)

            res = tailor_resume(base_resume, job, AtsConfig(mode="auto"), write_files=False)
            self.assertEqual(res.mode_used, "deterministic")
            self.assertIn("quota exceeded", res.notes or "")


if __name__ == "__main__":
    unittest.main()
