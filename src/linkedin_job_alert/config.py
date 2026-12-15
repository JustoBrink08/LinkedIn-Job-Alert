"""Configuration loading, validation, and automatic first-run setup."""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path
from typing import Any

from .models import (
    AgentReachConfig,
    AppConfig,
    AtsConfig,
    FilterConfig,
    NotificationConfig,
    SearchProfile,
)


def _as_str_list(value: Any) -> list[str]:
    if not value:
        return []
    return [str(v).strip() for v in value if str(v).strip()]


_FALLBACK_CONFIG = {
    "searches": [{"name": "swe-intern", "query": "Software Engineer Intern", "location": "United States", "limit": 15, "backend": "auto"}],
    "filters": {"max_age_hours": 24, "include_unknown_age": False, "job_types": ["internship"]},
    "notifications": {
        "discord_channel_id": "",
        "discord_token_env": "DISCORD_BOT_TOKEN",
        "digest_path": "alerts/latest_24h.md",
        "notify_on_first_run": True,
    },
    "ats": {"enabled": True, "base_resume_path": "resume.md", "output_dir": "tailored_resumes", "auto_tailor_new_jobs": True, "mode": "auto"},
}

_FALLBACK_RESUME = """# Your Name
City, State | email@example.com | github.com/yourhandle

## Summary
Software Engineering student experienced in Python, TypeScript, and SQL.

## Skills
- **Languages:** Python, TypeScript, SQL
- **Tools:** Git, Docker, REST APIs, PostgreSQL

## Education
B.S. in Computer Science

## Experience
### Software Engineering Intern — Company Name
- Built backend APIs and automated unit tests.
"""


def _resolve_template(rel_path: str) -> Path | None:
    for base in (Path.cwd(), Path(__file__).resolve().parents[2]):
        candidate = base / rel_path
        if candidate.is_file():
            return candidate
    return None


def ensure_default_workspace(
    config_path: Path = Path("config.json"),
    resume_path: Path = Path("resume.md"),
) -> None:
    """Create starter config.json and resume.md on first run when using default path."""
    if config_path != Path("config.json") or config_path.exists():
        return

    example_cfg = _resolve_template("config.example.json")
    example_resume = _resolve_template("examples/resume.example.md")
    raw = json.loads(example_cfg.read_text(encoding="utf-8")) if example_cfg else copy.deepcopy(_FALLBACK_CONFIG)
    if isinstance(raw, dict) and isinstance(raw.get("ats"), dict):
        raw["ats"]["base_resume_path"] = str(resume_path)
    config_path.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")

    created = [str(config_path)]
    if not resume_path.exists():
        resume_text = example_resume.read_text(encoding="utf-8") if example_resume else _FALLBACK_RESUME
        resume_path.write_text(resume_text, encoding="utf-8")
        created.append(str(resume_path))
    print(f"First-run setup created {', '.join(created)} (edit them to customize searches & resume).", file=sys.stderr)


def _load_dotenv(dotenv_path: Path) -> None:
    """Load KEY=VALUE pairs from .env without overriding existing environment variables."""
    if not dotenv_path.is_file():
        return
    for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, val)


def load_config(path: str | Path, *, auto_init: bool = False) -> AppConfig:
    """Load and validate an AppConfig from a JSON file."""
    config_path = Path(path)
    if auto_init:
        ensure_default_workspace(config_path)
    if not config_path.is_file():
        raise FileNotFoundError(f"Config file not found: {config_path}")

    _load_dotenv(config_path.resolve().parent / ".env")
    if Path.cwd() / ".env" != config_path.resolve().parent / ".env":
        _load_dotenv(Path.cwd() / ".env")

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
    notifications = NotificationConfig(
        discord_channel_id=str(notif_raw.get("discord_channel_id") or "").strip(),
        discord_token_env=str(notif_raw.get("discord_token_env") or "DISCORD_BOT_TOKEN").strip(),
        digest_path=str(notif_raw.get("digest_path", "alerts/latest_24h.md")),
        notify_on_first_run=bool(notif_raw.get("notify_on_first_run", True)),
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


def update_config_filters(
    path: str | Path,
    *,
    query: str | None = None,
    location: str | None = None,
    job_types: list[str] | None = None,
    work_modes: list[str] | None = None,
    any_keywords: list[str] | None = None,
) -> AppConfig:
    """Update search query/location and core filters inside config.json and reload."""
    config_path = Path(path)
    data = json.loads(config_path.read_text(encoding="utf-8")) if config_path.is_file() else {}
    if not isinstance(data, dict):
        data = {}

    searches = data.get("searches")
    if not isinstance(searches, list) or not searches:
        searches = [{"name": "primary", "query": query or "Software Engineer Intern", "location": location or "", "limit": 15, "backend": "auto"}]
    if query is not None and query.strip():
        searches[0]["query"] = query.strip()
    if location is not None:
        searches[0]["location"] = location.strip()
    data["searches"] = searches

    flt = data.setdefault("filters", {})
    if job_types is not None:
        flt["job_types"] = job_types
    if work_modes is not None:
        flt["work_modes"] = work_modes
    if any_keywords is not None:
        flt["any_keywords"] = any_keywords

    config_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return load_config(config_path)
