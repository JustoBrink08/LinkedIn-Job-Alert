"""Configuration loading, validation, and scaffolding."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import (
    AgentReachConfig,
    AppConfig,
    AtsConfig,
    EmailConfig,
    FilterConfig,
    NotificationConfig,
    SearchProfile,
)


def _as_str_list(value: Any) -> list[str]:
    if not value:
        return []
    return [str(v).strip() for v in value if str(v).strip()]


def load_config(path: str | Path) -> AppConfig:
    """Load and validate an AppConfig from a JSON file."""
    config_path = Path(path)
    if not config_path.is_file():
        raise FileNotFoundError(
            f"Config file not found: {config_path}. Run `linkedin-job-alert init` or copy config.example.json."
        )

    data = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Invalid config format in {config_path}: expected a JSON object.")

    ar_raw = data.get("agent_reach") or {}
    agent_reach = AgentReachConfig(
        binary=str(ar_raw.get("binary", "agent-reach")),
        backend=str(ar_raw.get("backend", "auto")),
        enrich_full_jd=bool(ar_raw.get("enrich_full_jd", True)),
        min_search_interval_seconds=float(ar_raw.get("min_search_interval_seconds", 10.0)),
        timeout_seconds=int(ar_raw.get("timeout_seconds", 90)),
    )

    searches = [
        SearchProfile(
            name=str(item.get("name") or item.get("query") or "search"),
            query=str(item["query"]),
            location=str(item.get("location") or ""),
            limit=int(item.get("limit", 15)),
            backend=str(item.get("backend") or agent_reach.backend or "auto"),
        )
        for item in (data.get("searches") or [])
        if isinstance(item, dict) and item.get("query")
    ]

    flt_raw = data.get("filters") or {}
    max_years = flt_raw.get("max_years_experience")
    filters = FilterConfig(
        max_age_hours=float(flt_raw.get("max_age_hours", 24.0)),
        include_unknown_age=bool(flt_raw.get("include_unknown_age", False)),
        job_types=[s.lower() for s in _as_str_list(flt_raw.get("job_types"))],
        work_modes=[s.lower() for s in _as_str_list(flt_raw.get("work_modes"))],
        experience_levels=[s.lower() for s in _as_str_list(flt_raw.get("experience_levels"))],
        max_years_experience=int(max_years) if max_years is not None else None,
        required_keywords=_as_str_list(flt_raw.get("required_keywords")),
        any_keywords=_as_str_list(flt_raw.get("any_keywords")),
        exclude_keywords=_as_str_list(flt_raw.get("exclude_keywords")),
        exclude_title_keywords=_as_str_list(flt_raw.get("exclude_title_keywords")),
        include_companies=_as_str_list(flt_raw.get("include_companies")),
        exclude_companies=_as_str_list(flt_raw.get("exclude_companies")),
        min_match_score=float(flt_raw.get("min_match_score", 0.0)),
    )

    notif_raw = data.get("notifications") or {}
    email_raw = notif_raw.get("email") or {}
    notifications = NotificationConfig(
        macos_notification=bool(notif_raw.get("macos_notification", True)),
        webhook_url=notif_raw.get("webhook_url") or None,
        digest_path=str(notif_raw.get("digest_path", "alerts/latest_24h.md")),
        notify_on_first_run=bool(notif_raw.get("notify_on_first_run", True)),
        email=EmailConfig(
            enabled=bool(email_raw.get("enabled", False)),
            smtp_host=str(email_raw.get("smtp_host", "smtp.gmail.com")),
            smtp_port=int(email_raw.get("smtp_port", 587)),
            username=str(email_raw.get("username", "")),
            password_env=str(email_raw.get("password_env", "SMTP_PASSWORD")),
            to_email=str(email_raw.get("to_email", "")),
        ),
    )

    ats_raw = data.get("ats") or {}
    ats = AtsConfig(
        enabled=bool(ats_raw.get("enabled", True)),
        base_resume_path=str(ats_raw.get("base_resume_path", "examples/resume.example.md")),
        output_dir=str(ats_raw.get("output_dir", "tailored_resumes")),
        auto_tailor_new_jobs=bool(ats_raw.get("auto_tailor_new_jobs", True)),
        mode=str(ats_raw.get("mode", "auto")).lower(),
        gemini_model=str(ats_raw.get("gemini_model", "gemini-2.5-flash")),
        max_keywords_to_add=int(ats_raw.get("max_keywords_to_add", 12)),
    )

    state_raw = data.get("state") or {}
    watch_raw = data.get("watch") or {}
    return AppConfig(
        agent_reach=agent_reach,
        searches=searches,
        filters=filters,
        notifications=notifications,
        ats=ats,
        db_path=str(state_raw.get("db_path", "data/jobs.db")),
        poll_interval_seconds=int(watch_raw.get("poll_interval_seconds", 1800)),
    )


def init_workspace(
    *,
    config_dest: Path = Path("config.json"),
    resume_dest: Path = Path("resume.md"),
    example_config: Path = Path("config.example.json"),
    example_resume: Path = Path("examples/resume.example.md"),
) -> list[str]:
    """Create starter config.json and resume.md if they do not exist yet."""
    created: list[str] = []
    if not config_dest.exists():
        if example_config.is_file():
            raw = json.loads(example_config.read_text(encoding="utf-8"))
        else:
            raw = {}
        if isinstance(raw, dict) and isinstance(raw.get("ats"), dict) and not resume_dest.exists():
            raw["ats"]["base_resume_path"] = str(resume_dest)
        config_dest.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
        created.append(str(config_dest))

    if not resume_dest.exists() and example_resume.is_file():
        resume_dest.write_text(example_resume.read_text(encoding="utf-8"), encoding="utf-8")
        created.append(str(resume_dest))

    return created
