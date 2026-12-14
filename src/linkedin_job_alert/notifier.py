"""Notification dispatchers (macOS desktop banner and 24-hour Markdown digest)."""

from __future__ import annotations

import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from .models import AtsTailorResult, JobListing, NotificationConfig


def _escape_applescript(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def send_macos_notification(title: str, subtitle: str, message: str) -> bool:
    """Trigger a native macOS Notification Center banner via osascript."""
    if sys.platform != "darwin":
        return False
    script = (
        f'display notification "{_escape_applescript(message)}" '
        f'with title "{_escape_applescript(title)}" '
        f'subtitle "{_escape_applescript(subtitle)}"'
    )
    proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, check=False)
    return proc.returncode == 0


def write_markdown_digest(
    digest_path: str | Path,
    jobs_24h: list[JobListing],
    *,
    tailored_map: dict[str, AtsTailorResult] | None = None,
) -> Path:
    """Write a Markdown digest of all matching listings posted in the last 24 hours."""
    out = Path(digest_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    tailored_map = tailored_map or {}
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    lines = [
        f"# LinkedIn Jobs Posted Within 24 Hours ({now_str})",
        "",
        f"Total matching listings: **{len(jobs_24h)}**",
        "",
    ]

    if not jobs_24h:
        lines.append("_No matching listings posted in the last 24 hours._")
    else:
        for idx, job in enumerate(jobs_24h, start=1):
            age = job.posted_age_text or "Recent"
            lines.extend([
                f"## {idx}. {job.title} — {job.company}",
                f"- **Location:** {job.location} ({job.work_mode})",
                f"- **Posted:** {age} (`{job.posted_at or 'unknown'}`)",
                f"- **Type / Level:** {job.job_type} / {job.experience_level}",
                f"- **Filter Match Score:** {job.match_score}%",
                f"- **Link:** {job.url}",
            ])
            if job.matched_keywords:
                lines.append(f"- **Matched Keywords:** {', '.join(job.matched_keywords)}")
            tailor_res = tailored_map.get(job.job_id)
            if tailor_res and tailor_res.output_dir:
                lines.append(
                    f"- **Tailored ATS Resume:** `{tailor_res.output_dir}` "
                    f"(ATS match {tailor_res.match_score_before}% → {tailor_res.match_score_after}%)"
                )
            lines.append("")

    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def dispatch_notifications(
    *,
    new_jobs: list[JobListing],
    all_24h_jobs: list[JobListing],
    config: NotificationConfig,
    tailored_map: dict[str, AtsTailorResult] | None = None,
) -> dict[str, bool | str]:
    """Deliver alerts and update the 24h Markdown digest."""
    results: dict[str, bool | str] = {}

    if config.digest_path:
        digest = write_markdown_digest(config.digest_path, all_24h_jobs, tailored_map=tailored_map)
        results["digest"] = str(digest)

    if new_jobs and config.macos_notification:
        first = new_jobs[0]
        subtitle = f"{first.title} @ {first.company}"
        msg = (
            f"{first.location} ({first.posted_age_text or 'new'})"
            if len(new_jobs) == 1
            else f"+{len(new_jobs) - 1} more matching listing(s) in the last 24h"
        )
        results["macos"] = send_macos_notification(
            f"LinkedIn Job Alert ({len(new_jobs)} new)",
            subtitle,
            msg,
        )

    return results
