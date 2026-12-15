"""Notification dispatchers (Discord Bot API and 24-hour Markdown digest)."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from .models import AtsTailorResult, JobListing, NotificationConfig

_LINKEDIN_BLUE = 0x0A66C2


def _build_job_embed(job: JobListing, tailor_res: AtsTailorResult | None) -> dict:
    fields = [
        {"name": "Location", "value": f"{job.location} ({job.work_mode})", "inline": True},
        {"name": "Posted", "value": job.posted_age_text or "Recent", "inline": True},
        {"name": "Type / Match", "value": f"{job.job_type} · {job.match_score}%", "inline": True},
    ]
    if tailor_res and tailor_res.output_dir:
        fields.append({
            "name": "ATS Tailored Resume",
            "value": f"{tailor_res.match_score_before}% → {tailor_res.match_score_after}% (`{tailor_res.output_dir}`)",
            "inline": False,
        })

    embed: dict = {
        "title": f"{job.title} — {job.company}"[:256],
        "color": _LINKEDIN_BLUE,
        "fields": fields,
    }
    if job.url:
        embed["url"] = job.url
    return embed


def send_discord_bot_notification(
    *,
    channel_id: str,
    bot_token: str,
    new_jobs: list[JobListing],
    tailored_map: dict[str, AtsTailorResult] | None = None,
) -> bool:
    """Post LinkedIn job alerts to a Discord channel using the Discord Bot REST API."""
    if not channel_id or not bot_token or not new_jobs:
        return False

    tailored_map = tailored_map or {}
    url = f"https://discord.com/api/v10/channels/{channel_id}/messages"
    headers = {
        "Authorization": f"Bot {bot_token}",
        "Content-Type": "application/json",
        "User-Agent": "DiscordBot (https://github.com/justinbrinkman/LinkedIn-Job-Alert, 0.1)",
    }

    for i in range(0, len(new_jobs), 10):
        chunk = new_jobs[i : i + 10]
        payload: dict = {"embeds": [_build_job_embed(j, tailored_map.get(j.job_id)) for j in chunk]}
        if i == 0:
            payload["content"] = f"**{len(new_jobs)} new LinkedIn listing(s) posted within 24 hours:**"

        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            if not (200 <= resp.status < 300):
                raise RuntimeError(f"Discord API returned HTTP {resp.status}")
    return True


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
    """Deliver alerts via Discord bot and update the 24h Markdown digest."""
    results: dict[str, bool | str] = {}

    if config.digest_path:
        digest = write_markdown_digest(config.digest_path, all_24h_jobs, tailored_map=tailored_map)
        results["digest"] = str(digest)

    if new_jobs and config.discord_channel_id:
        bot_token = os.environ.get(config.discord_token_env, "").strip()
        if not bot_token:
            results["discord"] = f"error: {config.discord_token_env} is not set"
        else:
            try:
                results["discord"] = send_discord_bot_notification(
                    channel_id=config.discord_channel_id,
                    bot_token=bot_token,
                    new_jobs=new_jobs,
                    tailored_map=tailored_map,
                )
            except (urllib.error.URLError, RuntimeError, OSError) as exc:
                results["discord"] = f"error: {exc}"

    return results
