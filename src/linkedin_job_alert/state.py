"""SQLite persistence for seen LinkedIn jobs, notifications, and run history."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .models import JobListing


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class StateStore:
    """Stores seen LinkedIn jobs and prevents duplicate notifications."""

    def __init__(self, db_path: str | Path = "data/jobs.db"):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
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
                );

                CREATE TABLE IF NOT EXISTS runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_at TEXT NOT NULL,
                    fetched_count INTEGER NOT NULL,
                    matched_count INTEGER NOT NULL,
                    new_count INTEGER NOT NULL,
                    notes TEXT
                );
                """
            )

    def has_any_jobs(self) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT 1 FROM seen_jobs LIMIT 1").fetchone()
            return row is not None

    def is_notified(self, job_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT notified_at FROM seen_jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
            return bool(row and row["notified_at"])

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

    def record_run(self, *, fetched_count: int, matched_count: int, new_count: int, notes: str = "") -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO runs (run_at, fetched_count, matched_count, new_count, notes) VALUES (?, ?, ?, ?, ?)",
                (_utc_now_iso(), fetched_count, matched_count, new_count, notes),
            )

    def get_recent_24h_jobs(self, *, max_age_hours: float = 24.0) -> list[dict]:
        """Return stored jobs posted (or first seen if posted_at missing) within 24 hours."""
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=max_age_hours)).isoformat().replace("+00:00", "Z")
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
            return [dict(row) for row in rows]

    def get_stats(self) -> dict:
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM seen_jobs").fetchone()[0]
            notified = conn.execute("SELECT COUNT(*) FROM seen_jobs WHERE notified_at IS NOT NULL").fetchone()[0]
            runs = conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
            last_run = conn.execute("SELECT run_at, fetched_count, matched_count, new_count FROM runs ORDER BY id DESC LIMIT 1").fetchone()
            return {
                "total_seen": total,
                "total_notified": notified,
                "total_runs": runs,
                "last_run": dict(last_run) if last_run else None,
            }
