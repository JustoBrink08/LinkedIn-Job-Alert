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
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    fatal_error_code: str | None = None


def _merge_job_fields(job: JobListing, richer: JobListing) -> JobListing:
    if len(richer.description) > len(job.description):
        job.description = richer.description
    if job.age_hours is None and richer.age_hours is not None:
        job.posted_at = richer.posted_at
        job.posted_age_text = richer.posted_age_text
        job.age_hours = richer.age_hours
    if job.company == "Unknown Company" and richer.company != "Unknown Company":
        job.company = richer.company
    if job.location == "Unspecified" and richer.location != "Unspecified":
        job.location = richer.location
    if not job.raw and richer.raw:
        job.raw = dict(richer.raw)
    return job


def _enrich_listing(
    job: JobListing,
    client: AgentReachClient,
    *,
    now: datetime | None = None,
) -> tuple[JobListing, str | None, str | None]:
    """Fetch full JD via `agent-reach linkedin read`. Returns (job, error_msg, fatal_code)."""
    if not job.url:
        return job, None, None
    try:
        full = client.read_linkedin_job(job.url, backend=job.backend, now=now)
    except AgentReachError as exc:
        fatal = exc.code if exc.code in STOP_ERROR_CODES else None
        return job, f"read {job.job_id}: {exc}", fatal
    if full is not None:
        _merge_job_fields(job, full)
    return job, None, None


def fetch_matching_24h_jobs(
    config: AppConfig,
    client: AgentReachClient,
    *,
    cached_jobs_by_id: dict[str, JobListing] | None = None,
    now: datetime | None = None,
) -> tuple[int, list[JobListing], list[str], str | None]:
    """Query configured searches, enrich new JDs, and apply <=24h + user filters."""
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
    # Pass 1 keeps unknown-age and unverified-description snippets so Pass 2 can enrich them.
    candidates = filter_listings(
        raw_jobs,
        config.filters,
        include_unknown_age_override=True if should_enrich else None,
        skip_description_checks=should_enrich,
    )

    if not should_enrich:
        return len(raw_jobs), candidates, errors, fatal_code

    cached_jobs_by_id = cached_jobs_by_id or {}
    final: list[JobListing] = []
    enrich_stopped = fatal_code is not None
    for job in candidates:
        cached = cached_jobs_by_id.get(job.job_id)
        if cached is not None:
            _merge_job_fields(job, cached)
        elif not enrich_stopped:
            job, err_msg, err_code = _enrich_listing(job, client, now=now)
            if err_msg:
                errors.append(err_msg)
            if err_code:
                fatal_code = err_code
                enrich_stopped = True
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
    notified_map = store.get_notified_jobs_map()

    fetched_count, matched_jobs, errors, fatal_code = fetch_matching_24h_jobs(
        config,
        client,
        cached_jobs_by_id=notified_map,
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
        else:
            summary.warnings.append(f"Base resume not found at `{resume_path}`; skipped ATS tailoring.")

    unnotified_jobs: list[JobListing] = []
    tailored_dirs: dict[str, str | None] = {}
    for job in matched_jobs:
        already_notified = job.job_id in notified_map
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
            tailored_dirs[job.job_id] = tailored_dir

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
        discord_res = summary.notification_results.get("discord")
        if isinstance(discord_res, str) and discord_res.startswith("error:"):
            summary.warnings.append(f"Discord notification failed ({discord_res})")
            if summary.notification_results.get("discord_permanent_error") and not summary.fatal_error_code:
                summary.fatal_error_code = "DISCORD_AUTH"
        elif isinstance(discord_res, str) and discord_res.startswith("skipped:"):
            summary.warnings.append(f"Discord alerts disabled ({discord_res})")

        # Only mark jobs notified after delivery succeeds (or when Discord is intentionally suppressed/unconfigured).
        if not should_notify or not config.notifications.discord_channel_id:
            ids_to_mark = [j.job_id for j in unnotified_jobs]
        else:
            delivered = summary.notification_results.get("discord_delivered_ids")
            ids_to_mark = list(delivered) if isinstance(delivered, list) else []

        for job_id in ids_to_mark:
            store.mark_notified(job_id, tailored_dir=tailored_dirs.get(job_id))

    return summary
