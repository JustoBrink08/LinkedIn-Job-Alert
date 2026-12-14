"""End-to-end job alert, 24h listing aggregation, notification, and ATS tailoring pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .agent_reach_client import AgentReachClient, AgentReachError, client_from_config
from .ats_tailor import read_resume_text, tailor_resume
from .filters import filter_listings, matches_filters
from .models import AppConfig, AtsTailorResult, JobListing
from .notifier import dispatch_notifications
from .state import StateStore

STOP_ERROR_CODES = frozenset({"NEED_LOGIN", "NEED_SETUP", "RATE_LIMITED", "PLATFORM_BLOCKED", "BUSY", "NOT_INSTALLED"})


@dataclass
class CheckSummary:
    """Result of one LinkedIn check cycle."""

    fetched_count: int = 0
    matched_24h_jobs: list[JobListing] = field(default_factory=list)
    new_jobs: list[JobListing] = field(default_factory=list)
    first_run_suppressed: bool = False
    tailored_results: dict[str, AtsTailorResult] = field(default_factory=dict)
    notification_results: dict[str, bool | str] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    fatal_error_code: str | None = None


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


def fetch_matching_24h_jobs(
    config: AppConfig,
    client: AgentReachClient,
    *,
    skip_enrich_ids: set[str] | None = None,
    now: datetime | None = None,
) -> tuple[int, list[JobListing], list[str], str | None]:
    """Query all configured searches, optionally enrich JDs, and apply <=24h + user filters."""
    raw_jobs: list[JobListing] = []
    errors: list[str] = []
    fatal_code: str | None = None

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
            if exc.code in STOP_ERROR_CODES:
                fatal_code = exc.code
                break

    should_enrich = config.agent_reach.enrich_full_jd
    # Allow unknown-age snippets through pass 1 so _enrich_listing can recover their posting time.
    candidates = filter_listings(
        raw_jobs,
        config.filters,
        include_unknown_age_override=True if should_enrich else None,
    )

    if not should_enrich:
        return len(raw_jobs), candidates, errors, fatal_code

    skip_enrich_ids = skip_enrich_ids or set()
    final: list[JobListing] = []
    for job in candidates:
        if job.job_id not in skip_enrich_ids:
            job = _enrich_listing(job, client, now=now)
        ok, _ = matches_filters(job, config.filters)
        if ok:
            final.append(job)

    return len(raw_jobs), final, errors, fatal_code


def run_check_once(
    config: AppConfig,
    *,
    client: AgentReachClient | None = None,
    store: StateStore | None = None,
    dry_run: bool = False,
    tailor_resumes: bool = True,
    now: datetime | None = None,
) -> CheckSummary:
    """Run one complete check: search -> enrich -> 24h filter -> notify -> ATS tailor."""
    client = client or client_from_config(config)
    store = store or StateStore(config.db_path)
    had_prior_jobs = store.has_any_jobs()

    already_notified_ids = {
        row.job_id for row in store.get_recent_24h_jobs(max_age_hours=config.filters.max_age_hours * 7)
        if store.is_notified(row.job_id)
    }

    fetched_count, matched_jobs, errors, fatal_code = fetch_matching_24h_jobs(
        config,
        client,
        skip_enrich_ids=already_notified_ids,
        now=now,
    )
    summary = CheckSummary(
        fetched_count=fetched_count,
        matched_24h_jobs=matched_jobs,
        errors=errors,
        fatal_error_code=fatal_code,
    )

    base_resume_text: str | None = None
    if tailor_resumes and config.ats.enabled and config.ats.auto_tailor_new_jobs:
        resume_path = Path(config.ats.base_resume_path)
        if resume_path.is_file():
            base_resume_text = read_resume_text(resume_path)

    unnotified_jobs: list[JobListing] = []
    for job in matched_jobs:
        already_notified = store.is_notified(job.job_id)
        if not dry_run:
            store.upsert_job(job)

        if not already_notified:
            unnotified_jobs.append(job)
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

    should_notify = bool(unnotified_jobs) and (had_prior_jobs or config.notifications.notify_on_first_run)
    summary.new_jobs = unnotified_jobs if should_notify else []
    summary.first_run_suppressed = bool(unnotified_jobs) and not should_notify

    if not dry_run:
        summary.notification_results = dispatch_notifications(
            new_jobs=summary.new_jobs,
            all_24h_jobs=matched_jobs,
            config=config.notifications,
            tailored_map=summary.tailored_results,
        )

    return summary
