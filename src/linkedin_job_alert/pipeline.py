"""End-to-end job alert, 24h listing aggregation, notification, and ATS tailoring pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .agent_reach_client import AgentReachClient, AgentReachError
from .ats_tailor import read_resume_text, tailor_resume
from .filters import filter_listings, matches_filters
from .models import AppConfig, AtsTailorResult, JobListing
from .notifier import dispatch_notifications
from .state import StateStore


@dataclass
class CheckSummary:
    """Result of one LinkedIn check cycle."""

    fetched_count: int = 0
    matched_24h_jobs: list[JobListing] = field(default_factory=list)
    new_jobs: list[JobListing] = field(default_factory=list)
    tailored_results: dict[str, AtsTailorResult] = field(default_factory=dict)
    notification_results: dict[str, bool | str] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)


def fetch_matching_24h_jobs(
    config: AppConfig,
    client: AgentReachClient,
    *,
    now: datetime | None = None,
) -> tuple[int, list[JobListing], list[str]]:
    """Query all configured search profiles via AgentReach and filter to <= max_age_hours."""
    raw_jobs: list[JobListing] = []
    errors: list[str] = []

    for profile in config.searches:
        try:
            items = client.search_linkedin_jobs(
                query=profile.query,
                location=profile.location,
                limit=profile.limit,
                backend=profile.backend,
                search_profile=profile.name,
                now=now,
            )
            raw_jobs.extend(items)
        except AgentReachError as exc:
            errors.append(f"{profile.name}: {exc}")
            # Stop immediately on rate-limit, auth, busy, or platform block per AgentReach rules.
            if exc.code in {"NEED_LOGIN", "NEED_SETUP", "RATE_LIMITED", "PLATFORM_BLOCKED", "BUSY"}:
                break

    matched = filter_listings(raw_jobs, config.filters)
    return len(raw_jobs), matched, errors


def _enrich_listing(
    job: JobListing,
    client: AgentReachClient,
    *,
    now: datetime | None = None,
) -> JobListing:
    """Fetch full JD via `agent-reach linkedin read` when available."""
    if not job.url:
        return job
    try:
        full = client.read_linkedin_job(job.url, backend=job.backend, now=now)
    except AgentReachError:
        return job
    if full is None:
        return job

    if len(full.description) > len(job.description):
        job.description = full.description
    if job.age_hours is None and full.age_hours is not None:
        job.posted_at = full.posted_at
        job.posted_age_text = full.posted_age_text
        job.age_hours = full.age_hours
    if job.company == "Unknown Company" and full.company != "Unknown Company":
        job.company = full.company
    if job.location == "Unspecified" and full.location != "Unspecified":
        job.location = full.location
    return job


def run_check_once(
    config: AppConfig,
    *,
    client: AgentReachClient | None = None,
    store: StateStore | None = None,
    dry_run: bool = False,
    tailor_resumes: bool = True,
    now: datetime | None = None,
) -> CheckSummary:
    """Run one complete check: search -> 24h filter -> enrich -> notify -> ATS tailor."""
    client = client or AgentReachClient(
        binary=config.agent_reach.binary,
        min_search_interval_seconds=config.agent_reach.min_search_interval_seconds,
        timeout_seconds=config.agent_reach.timeout_seconds,
    )
    store = store or StateStore(config.db_path)
    had_prior_jobs = store.has_any_jobs()

    fetched_count, candidate_jobs, errors = fetch_matching_24h_jobs(config, client, now=now)
    summary = CheckSummary(fetched_count=fetched_count, errors=errors)

    base_resume_text: str | None = None
    if tailor_resumes and config.ats.enabled and config.ats.auto_tailor_new_jobs:
        resume_path = Path(config.ats.base_resume_path)
        if resume_path.is_file():
            base_resume_text = read_resume_text(resume_path)

    final_24h_jobs: list[JobListing] = []
    for job in candidate_jobs:
        already_notified = store.is_notified(job.job_id)
        if not already_notified and config.agent_reach.enrich_full_jd:
            job = _enrich_listing(job, client, now=now)
            ok, _ = matches_filters(job, config.filters)
            if not ok:
                continue

        final_24h_jobs.append(job)
        if not dry_run:
            store.upsert_job(job)

        if not already_notified:
            summary.new_jobs.append(job)
            tailored_dir: str | None = None
            if base_resume_text is not None:
                tailor_res = tailor_resume(
                    base_resume_text,
                    job,
                    config.ats,
                    write_files=not dry_run,
                )
                summary.tailored_results[job.job_id] = tailor_res
                tailored_dir = tailor_res.output_dir
            if not dry_run:
                store.mark_notified(job.job_id, tailored_dir=tailored_dir)

    summary.matched_24h_jobs = final_24h_jobs

    should_notify = bool(summary.new_jobs) and (had_prior_jobs or config.notifications.notify_on_first_run)
    if not dry_run:
        summary.notification_results = dispatch_notifications(
            new_jobs=summary.new_jobs if should_notify else [],
            all_24h_jobs=final_24h_jobs,
            config=config.notifications,
            tailored_map=summary.tailored_results,
        )
        store.record_run(
            fetched_count=fetched_count,
            matched_count=len(final_24h_jobs),
            new_count=len(summary.new_jobs),
            notes="; ".join(errors),
        )

    return summary
