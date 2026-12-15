"""SQLite persistence for seen LinkedIn jobs and duplicate-alert prevention."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

from .models import JobListing


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class StateStore:
    """Stores seen LinkedIn jobs and prevents duplicate notifications."""

    def __init__(self, db_path: str | Path = "data/jobs.db"):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS seen_jobs (
                    job_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    company TEXT NOT NULL,
                    location TEXT NOT NULL,
                    url TEXT NOT NULL,
                    posted_at TEXT,
                    posted_age_text TEXT,
                    age_hours REAL,
                    description TEXT,
                    backend TEXT,
                    search_profile TEXT,
                    job_type TEXT,
                    work_mode TEXT,
                    experience_level TEXT,
                    match_score REAL,
                    first_seen_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    notified_at TEXT,
                    tailored_dir TEXT
                )
                """
            )

    def has_any_jobs(self) -> bool:
        with self._connect() as conn:
            return conn.execute("SELECT 1 FROM seen_jobs LIMIT 1").fetchone() is not None

    def upsert_job(self, job: JobListing) -> bool:
        """Insert or update a job listing. Returns True if this job_id is newly seen."""
        now_iso = _utc_now_iso()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT job_id FROM seen_jobs WHERE job_id = ?",
                (job.job_id,),
            ).fetchone()

            if existing is None:
                conn.execute(
                    """
                    INSERT INTO seen_jobs (
                        job_id, title, company, location, url, posted_at, posted_age_text,
                        age_hours, description, backend, search_profile, job_type, work_mode,
                        experience_level, match_score, first_seen_at, last_seen_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        job.job_id,
                        job.title,
                        job.company,
                        job.location,
                        job.url,
                        job.posted_at,
                        job.posted_age_text,
                        job.age_hours,
                        job.description,
                        job.backend,
                        job.search_profile,
                        job.job_type,
                        job.work_mode,
                        job.experience_level,
                        job.match_score,
                        now_iso,
                        now_iso,
                    ),
                )
                return True

            conn.execute(
                """
                UPDATE seen_jobs
                SET title = ?, company = ?, location = ?, url = ?,
                    posted_at = COALESCE(?, posted_at),
                    posted_age_text = COALESCE(?, posted_age_text),
                    age_hours = COALESCE(?, age_hours),
                    description = CASE WHEN length(?) > length(COALESCE(description, '')) THEN ? ELSE description END,
                    backend = ?, search_profile = ?, job_type = ?, work_mode = ?,
                    experience_level = ?, match_score = ?, last_seen_at = ?
                WHERE job_id = ?
                """,
                (
                    job.title,
                    job.company,
                    job.location,
                    job.url,
                    job.posted_at,
                    job.posted_age_text,
                    job.age_hours,
                    job.description,
                    job.description,
                    job.backend,
                    job.search_profile,
                    job.job_type,
                    job.work_mode,
                    job.experience_level,
                    job.match_score,
                    now_iso,
                    job.job_id,
                ),
            )
            return False

    def mark_notified(self, job_id: str, *, tailored_dir: str | None = None) -> None:
        now_iso = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE seen_jobs
                SET notified_at = COALESCE(notified_at, ?),
                    tailored_dir = COALESCE(?, tailored_dir)
                WHERE job_id = ?
                """,
                (now_iso, tailored_dir, job_id),
            )

    def _row_to_listing(self, row: sqlite3.Row, *, now: datetime) -> JobListing:
        age_hours = row["age_hours"]
        if row["posted_at"]:
            dt = datetime.fromisoformat(row["posted_at"].replace("Z", "+00:00"))
            age_hours = round(max(0.0, (now - dt).total_seconds() / 3600.0), 2)
        return JobListing(
            job_id=row["job_id"],
            title=row["title"],
            company=row["company"],
            location=row["location"],
            url=row["url"],
            posted_at=row["posted_at"],
            posted_age_text=row["posted_age_text"],
            age_hours=age_hours,
            description=row["description"] or "",
            backend=row["backend"] or "public-web",
            search_profile=row["search_profile"] or "",
            job_type=row["job_type"] or "unknown",
            work_mode=row["work_mode"] or "unknown",
            experience_level=row["experience_level"] or "unknown",
            match_score=float(row["match_score"] or 0.0),
            raw={"employment_type": row["job_type"]} if row["job_type"] and row["job_type"] != "unknown" else {},
        )

    def get_job_by_id(self, job_id: str) -> JobListing | None:
        """Fetch a single stored job listing by job_id."""
        now = datetime.now(timezone.utc).replace(microsecond=0)
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM seen_jobs WHERE job_id = ?", (job_id,)).fetchone()
        return self._row_to_listing(row, now=now) if row else None

    def get_tailored_dir(self, job_id: str) -> str | None:
        """Return saved tailored_dir for a job_id if present."""
        with self._connect() as conn:
            row = conn.execute("SELECT tailored_dir FROM seen_jobs WHERE job_id = ?", (job_id,)).fetchone()
        return str(row["tailored_dir"]) if row and row["tailored_dir"] else None

    def get_notified_jobs_map(self) -> dict[str, JobListing]:
        """Return all previously notified jobs keyed by job_id in one query."""
        now = datetime.now(timezone.utc).replace(microsecond=0)
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM seen_jobs WHERE notified_at IS NOT NULL").fetchall()
        return {row["job_id"]: self._row_to_listing(row, now=now) for row in rows}

    def get_recent_24h_jobs(self, *, max_age_hours: float = 24.0) -> list[JobListing]:
        """Return stored jobs posted (or first seen if posted_at missing) within window."""
        cutoff = (
            (datetime.now(timezone.utc) - timedelta(hours=max_age_hours))
            .replace(microsecond=0)
            .isoformat()
            .replace("+00:00", "Z")
        )
        now = datetime.now(timezone.utc).replace(microsecond=0)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM seen_jobs
                WHERE (posted_at IS NOT NULL AND posted_at >= ?)
                   OR (posted_at IS NULL AND first_seen_at >= ?)
                ORDER BY COALESCE(age_hours, 999999.0) ASC, match_score DESC, first_seen_at DESC
                """,
                (cutoff, cutoff),
            ).fetchall()

        return [self._row_to_listing(row, now=now) for row in rows]
