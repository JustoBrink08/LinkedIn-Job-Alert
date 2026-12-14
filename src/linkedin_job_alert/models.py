"""Core domain models for LinkedIn Job Alert."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class SearchProfile:
    """One LinkedIn job search query configuration."""

    name: str
    query: str
    location: str = ""
    limit: int = 15
    backend: str = "auto"  # "auto" | "opencli" | "public-web"


@dataclass
class FilterConfig:
    """User-customizable job filtering criteria."""

    max_age_hours: float = 24.0
    include_unknown_age: bool = False
    job_types: list[str] = field(default_factory=list)
    work_modes: list[str] = field(default_factory=list)
    experience_levels: list[str] = field(default_factory=list)
    max_years_experience: int | None = None
    required_keywords: list[str] = field(default_factory=list)
    any_keywords: list[str] = field(default_factory=list)
    exclude_keywords: list[str] = field(default_factory=list)
    exclude_title_keywords: list[str] = field(default_factory=list)
    include_companies: list[str] = field(default_factory=list)
    exclude_companies: list[str] = field(default_factory=list)
    min_match_score: float = 0.0


@dataclass
class EmailConfig:
    """Optional SMTP email notification settings."""

    enabled: bool = False
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    username: str = ""
    password_env: str = "SMTP_PASSWORD"
    to_email: str = ""


@dataclass
class NotificationConfig:
    """Notification delivery configuration."""

    macos_notification: bool = True
    webhook_url: str | None = None
    digest_path: str = "alerts/latest_24h.md"
    notify_on_first_run: bool = True
    email: EmailConfig = field(default_factory=EmailConfig)


@dataclass
class AtsConfig:
    """ATS resume tailoring configuration."""

    enabled: bool = True
    base_resume_path: str = "examples/resume.example.md"
    output_dir: str = "tailored_resumes"
    auto_tailor_new_jobs: bool = True
    mode: str = "auto"  # "auto" | "gemini" | "deterministic"
    gemini_model: str = "gemini-2.5-flash"
    max_keywords_to_add: int = 12


@dataclass
class AgentReachConfig:
    """AgentReach CLI invocation configuration."""

    binary: str = "agent-reach"
    backend: str = "auto"
    enrich_full_jd: bool = True
    min_search_interval_seconds: float = 10.0
    timeout_seconds: int = 90


@dataclass
class AppConfig:
    """Top-level application configuration."""

    agent_reach: AgentReachConfig = field(default_factory=AgentReachConfig)
    searches: list[SearchProfile] = field(default_factory=list)
    filters: FilterConfig = field(default_factory=FilterConfig)
    notifications: NotificationConfig = field(default_factory=NotificationConfig)
    ats: AtsConfig = field(default_factory=AtsConfig)
    db_path: str = "data/jobs.db"
    poll_interval_seconds: int = 1800


@dataclass
class JobListing:
    """Normalized LinkedIn job posting returned from AgentReach."""

    job_id: str
    title: str
    company: str
    location: str
    url: str
    posted_at: str | None = None
    posted_age_text: str | None = None
    age_hours: float | None = None
    description: str = ""
    backend: str = "public-web"
    search_profile: str = ""
    job_type: str = "unknown"
    work_mode: str = "unknown"
    experience_level: str = "unknown"
    years_required: int | None = None
    match_score: float = 0.0
    matched_keywords: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class AtsAuditResult:
    """ATS formatting and standard compliance report."""

    passed: bool
    score: int
    issues: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class AtsTailorResult:
    """Output of tailoring a base resume for a specific job posting."""

    job_id: str
    job_title: str
    company: str
    mode_used: str
    tailored_markdown: str
    tailored_plain_text: str
    match_score_before: float
    match_score_after: float
    matched_keywords: list[str] = field(default_factory=list)
    added_or_upgraded_keywords: list[str] = field(default_factory=list)
    missing_jd_keywords: list[str] = field(default_factory=list)
    audit: AtsAuditResult = field(default_factory=lambda: AtsAuditResult(passed=True, score=100))
    output_dir: str | None = None
    files_written: list[str] = field(default_factory=list)
