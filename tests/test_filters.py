import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from linkedin_job_alert.filters import classify_listing, filter_listings
from linkedin_job_alert.models import FilterConfig, JobListing


class FilterTests(unittest.TestCase):
    def _make_job(self, job_id: str, title: str, company: str, desc: str, age_hours: float | None = 3.0) -> JobListing:
        return JobListing(
            job_id=job_id,
            title=title,
            company=company,
            location="Remote",
            url=f"https://www.linkedin.com/jobs/view/{job_id}",
            age_hours=age_hours,
            description=desc,
        )

    def test_filters_by_24h_type_years_and_keywords(self) -> None:
        cfg = FilterConfig(
            max_age_hours=24.0,
            job_types=["internship"],
            work_modes=["remote", "hybrid"],
            experience_levels=["internship", "entry"],
            max_years_experience=2,
            any_keywords=["Python", "TypeScript"],
            exclude_title_keywords=["Senior"],
            exclude_keywords=["unpaid"],
            exclude_companies=["BadCo"],
        )

        jobs = [
            self._make_job("1", "Software Engineer Intern", "GoodCo", "Remote internship using Python and SQL.", 2.0),
            self._make_job("2", "Senior Software Engineer", "GoodCo", "Remote Python role requiring 6+ years experience.", 1.0),
            self._make_job("3", "Software Engineer Intern", "BadCo", "Remote Python internship.", 1.0),
            self._make_job("4", "Software Engineer Intern", "OldCo", "Remote Python internship.", 30.0),
            self._make_job("5", "Software Engineer Intern", "UnpaidCo", "Unpaid remote Python internship.", 4.0),
            self._make_job("6", "Marketing Intern", "GoodCo", "Remote marketing role using Excel.", 2.0),
        ]

        matched = filter_listings(jobs, cfg)
        self.assertEqual([j.job_id for j in matched], ["1"])
        self.assertEqual(matched[0].job_type, "internship")
        self.assertEqual(matched[0].work_mode, "remote")
        self.assertIn("Python", matched[0].matched_keywords)

    def test_senior_mentor_interns_not_classified_as_internship(self) -> None:
        job = self._make_job(
            "10",
            "Senior Backend Engineer",
            "GoodCo",
            "Full-time role where you will mentor interns and lead the internship program.",
        )
        classify_listing(job)
        self.assertEqual(job.job_type, "full_time")
        self.assertEqual(job.experience_level, "senior")

    def test_max_years_uses_highest_stated_requirement(self) -> None:
        cfg = FilterConfig(max_age_hours=24.0, max_years_experience=2)
        job = self._make_job(
            "11",
            "Software Engineer",
            "GoodCo",
            "Requires 5+ years of software experience and 1 year of Python experience.",
        )
        matched = filter_listings([job], cfg)
        self.assertEqual(matched, [])
        self.assertEqual(job.years_required, 5)


if __name__ == "__main__":
    unittest.main()
