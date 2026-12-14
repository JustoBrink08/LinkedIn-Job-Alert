import io
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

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

    def test_read_docx_stdlib_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            docx_path = Path(tmpdir) / "sample.docx"
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr(
                    "word/document.xml",
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                    "<w:body><w:p><w:r><w:t>Jane Doe - Python Engineer</w:t></w:r></w:p></w:body>"
                    "</w:document>",
                )
            docx_path.write_bytes(buf.getvalue())
            text = read_resume_text(docx_path)
            self.assertIn("Jane Doe - Python Engineer", text)


if __name__ == "__main__":
    unittest.main()
