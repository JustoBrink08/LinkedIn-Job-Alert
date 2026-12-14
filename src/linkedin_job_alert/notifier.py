"""Notification dispatchers (macOS desktop, Webhook, Email, Markdown digest)."""

from __future__ import annotations

import json
import os
import smtplib
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone
from email.message import EmailMessage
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


def send_webhook(webhook_url: str, new_jobs: list[JobListing]) -> bool:
    """Send a JSON alert payload compatible with Slack, Discord, and generic webhooks."""
    lines = [f"*{len(new_jobs)} new LinkedIn job(s) matching your filters (<=24h):*"]
    for job in new_jobs[:10]:
        age = job.posted_age_text or "recent"
        lines.append(f"- {job.title} @ {job.company} ({job.location}) [{age}] — {job.url}")
    summary_text = "\n".join(lines)

    payload = {
        "text": summary_text,
        "content": summary_text,
        "jobs": [
            {
                "job_id": j.job_id,
                "title": j.title,
                "company": j.company,
                "location": j.location,
                "url": j.url,
                "posted_age": j.posted_age_text,
                "match_score": j.match_score,
            }
            for j in new_jobs
        ],
    }
    req = urllib.request.Request(
        webhook_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "linkedin-job-alert/0.1"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return 200 <= resp.status < 300


def send_email_alert(config: NotificationConfig, new_jobs: list[JobListing]) -> bool:
    """Send an optional SMTP TLS email alert."""
    ec = config.email
    if not ec.enabled or not ec.to_email or not ec.username:
        return False
    password = os.environ.get(ec.password_env, "")
    if not password:
        return False

    msg = EmailMessage()
    msg["Subject"] = f"[LinkedIn Job Alert] {len(new_jobs)} new matching role(s) posted in last 24h"
    msg["From"] = ec.username
    msg["To"] = ec.to_email

    body_lines = [f"Found {len(new_jobs)} new LinkedIn listing(s) posted within 24 hours:\n"]
    for job in new_jobs:
        body_lines.append(
            f"- {job.title} @ {job.company} ({job.location})\n"
            f"  Posted: {job.posted_age_text or 'Recent'} | Match: {job.match_score}%\n"
            f"  URL: {job.url}\n"
        )
    msg.set_content("\n".join(body_lines))

    with smtplib.SMTP(ec.smtp_host, ec.smtp_port, timeout=20) as smtp:
        smtp.starttls()
        smtp.login(ec.username, password)
        smtp.send_message(msg)
    return True


def write_markdown_digest(
    digest_path: str | Path,
    jobs_24h: list[JobListing],
    *,
    tailored_map: dict[str, AtsTailorResult] | None = None,
) -> Path:
    """Write a clean Markdown digest of all matching listings posted in the last 24 hours."""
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
    """Deliver alerts across all enabled channels and update the 24h Markdown digest."""
    results: dict[str, bool | str] = {}

    if config.digest_path:
        digest = write_markdown_digest(config.digest_path, all_24h_jobs, tailored_map=tailored_map)
        results["digest"] = str(digest)

    if not new_jobs:
        return results

    if config.macos_notification:
        first = new_jobs[0]
        subtitle = f"{first.title} @ {first.company}"
        if len(new_jobs) == 1:
            msg = f"{first.location} ({first.posted_age_text or 'new'})"
        else:
            msg = f"+{len(new_jobs) - 1} more matching listing(s) in the last 24h"
        results["macos"] = send_macos_notification(
            f"LinkedIn Job Alert ({len(new_jobs)} new)",
            subtitle,
            msg,
        )

    if config.webhook_url:
        try:
            results["webhook"] = send_webhook(config.webhook_url, new_jobs)
        except Exception as exc:
            results["webhook"] = f"error: {exc}"

    if config.email.enabled:
        try:
            results["email"] = send_email_alert(config, new_jobs)
        except Exception as exc:
            results["email"] = f"error: {exc}"

    return results
