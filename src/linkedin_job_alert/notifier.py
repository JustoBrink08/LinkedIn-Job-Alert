"""Notification dispatchers (Discord Bot REST API, components, and Markdown digest)."""

from __future__ import annotations

import http.client
import json
import os
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .models import AtsTailorResult, JobListing, NotificationConfig

_LINKEDIN_BLUE = 0x0A66C2
_EMBEDS_PER_MESSAGE = 5
DISCORD_API_BASE = "https://discord.com/api/v10"
DISCORD_USER_AGENT = "DiscordBot (https://github.com/justinbrinkman/LinkedIn-Job-Alert, 0.1)"


class DiscordDeliveryError(RuntimeError):
    """Raised when Discord Bot delivery fails, tracking any jobs already posted."""

    def __init__(self, message: str, *, delivered_ids: list[str] | None = None, permanent: bool = False):
        super().__init__(message)
        self.delivered_ids = delivered_ids or []
        self.permanent = permanent


def _clamp(value: str | None, limit: int = 1024, fallback: str = "N/A") -> str:
    text = (value or "").strip() or fallback
    if len(text) <= limit:
        return text
    return text[: limit - 3].rstrip() + "..."


def discord_headers(bot_token: str | None = None, *, content_type: str = "application/json") -> dict[str, str]:
    headers = {"User-Agent": DISCORD_USER_AGENT}
    if content_type:
        headers["Content-Type"] = content_type
    if bot_token:
        headers["Authorization"] = f"Bot {bot_token}"
    return headers


def _build_job_embed(job: JobListing, tailor_res: AtsTailorResult | None) -> dict:
    fields = [
        {"name": "Location", "value": _clamp(f"{job.location} ({job.work_mode})"), "inline": True},
        {"name": "Posted", "value": _clamp(job.posted_age_text or "Recent"), "inline": True},
        {"name": "Type / Match", "value": _clamp(f"{job.job_type} · {job.match_score}%"), "inline": True},
    ]
    if tailor_res and tailor_res.output_dir:
        ats_val = f"{tailor_res.match_score_before}% → {tailor_res.match_score_after}% (`{tailor_res.output_dir}`)"
        fields.append({"name": "ATS Tailored Resume", "value": _clamp(ats_val), "inline": False})

    embed: dict = {
        "title": _clamp(f"{job.title} — {job.company}", limit=256, fallback="LinkedIn Job"),
        "color": _LINKEDIN_BLUE,
        "fields": fields,
    }
    if job.url and job.url.startswith(("http://", "https://")):
        embed["url"] = job.url
    return embed


def build_job_components(jobs: list[JobListing]) -> list[dict]:
    """Build clickable Discord ActionRows (ATS Resume buttons + Apply link) for up to 5 jobs."""
    tailor_buttons = [
        {
            "type": 2,
            "style": 1,  # Primary blurple
            "label": _clamp(f"📄 ATS · {j.company}", limit=80, fallback="📄 ATS Resume"),
            "custom_id": f"lja:tailor:{j.job_id}"[:100],
        }
        for j in jobs[:_EMBEDS_PER_MESSAGE]
    ]
    rows: list[dict] = [{"type": 1, "components": tailor_buttons}]
    if len(jobs) == 1 and jobs[0].url.startswith(("http://", "https://")):
        rows.append({
            "type": 1,
            "components": [{"type": 2, "style": 5, "label": "Apply on LinkedIn", "url": jobs[0].url}],
        })
    return rows


def build_control_panel_payload(*, watching: bool, interval_seconds: int) -> dict:
    """Build the Discord Control Panel embed and clickable buttons."""
    watch_mins = max(1, interval_seconds // 60)
    watch_label = f"⏱️ Auto-Watch: ON ({watch_mins}m)" if watching else "⏱️ Auto-Watch: OFF"
    watch_style = 3 if watching else 2  # Green when active, grey when paused
    return {
        "embeds": [
            {
                "title": "LinkedIn Job Alert — Control Panel",
                "description": (
                    "Click a button below instead of typing CLI commands:\n"
                    "• **Check Now** — fetch `<= 24h` LinkedIn matches & post alerts\n"
                    "• **24h Jobs** — view all matching listings from the past 24 hours\n"
                    "• **Tailor Resume** — paste any LinkedIn URL or JD to generate ATS files\n"
                    "• **Filters** — edit search query, location, role type & keywords\n"
                    "• **Auto-Watch** — toggle background polling on/off"
                ),
                "color": _LINKEDIN_BLUE,
            }
        ],
        "components": [
            {
                "type": 1,
                "components": [
                    {"type": 2, "style": 1, "label": "🔍 Check Now", "custom_id": "lja:check"},
                    {"type": 2, "style": 2, "label": "📋 24h Jobs", "custom_id": "lja:jobs24h"},
                    {"type": 2, "style": 1, "label": "📄 Tailor Resume", "custom_id": "lja:tailor_modal"},
                    {"type": 2, "style": 2, "label": "⚙️ Filters", "custom_id": "lja:filters_modal"},
                    {"type": 2, "style": watch_style, "label": watch_label[:80], "custom_id": "lja:toggle_watch"},
                ],
            }
        ],
    }


def _extract_http_error(exc: urllib.error.HTTPError) -> tuple[str, float | None]:
    detail = exc.reason or f"HTTP {exc.code}"
    retry_after: float | None = None
    try:
        raw_body = exc.read().decode("utf-8", errors="replace").strip()
    except Exception:
        raw_body = ""

    if raw_body:
        try:
            data = json.loads(raw_body)
            if isinstance(data, dict):
                detail = str(data.get("message") or detail)
                if data.get("retry_after") is not None:
                    retry_after = float(data["retry_after"])
        except ValueError:
            detail = raw_body[:200]

    if retry_after is None and exc.headers:
        hdr = exc.headers.get("Retry-After")
        if hdr:
            try:
                retry_after = float(hdr)
            except ValueError:
                pass
    return f"HTTP {exc.code}: {detail}", retry_after


def discord_json_request(
    url: str,
    *,
    method: str = "POST",
    payload: dict | None = None,
    bot_token: str | None = None,
) -> dict:
    """Send a JSON request to Discord REST API with single 429 retry."""
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = discord_headers(bot_token, content_type="application/json" if body is not None else "")
    for attempt in range(2):
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                if not (200 <= resp.status < 300):
                    raise DiscordDeliveryError(f"Discord API returned HTTP {resp.status}")
                raw = resp.read().decode("utf-8", errors="replace").strip()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            try:
                msg, retry_after = _extract_http_error(exc)
            finally:
                exc.close()
            if exc.code == 429 and attempt == 0:
                time.sleep(min(max(retry_after or 1.0, 0.1), 10.0))
                continue
            permanent = exc.code in {400, 401, 403, 404}
            raise DiscordDeliveryError(msg, permanent=permanent) from exc
    return {}


def discord_multipart_request(
    url: str,
    *,
    method: str = "PATCH",
    payload: dict,
    file_paths: list[str | Path],
    bot_token: str | None = None,
) -> dict:
    """Upload files alongside a JSON payload using multipart/form-data."""
    existing_files = [Path(fpath) for fpath in file_paths if Path(fpath).is_file()]
    body_payload = dict(payload)
    if existing_files:
        body_payload["attachments"] = [
            {"id": idx, "filename": p.name} for idx, p in enumerate(existing_files)
        ]

    boundary = f"----LjaBoundary{uuid.uuid4().hex}"
    chunks: list[bytes] = [
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="payload_json"\r\n'
            f"Content-Type: application/json\r\n\r\n"
            f"{json.dumps(body_payload)}\r\n"
        ).encode("utf-8")
    ]
    for idx, p in enumerate(existing_files):
        chunks.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="files[{idx}]"; filename="{p.name}"\r\n'
                f"Content-Type: text/plain; charset=utf-8\r\n\r\n"
            ).encode("utf-8")
            + p.read_bytes()
            + b"\r\n"
        )
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))

    body = b"".join(chunks)
    headers = discord_headers(bot_token, content_type=f"multipart/form-data; boundary={boundary}")
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8", errors="replace").strip()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        try:
            msg, _ = _extract_http_error(exc)
        finally:
            exc.close()
        raise DiscordDeliveryError(msg, permanent=exc.code in {400, 401, 403, 404}) from exc
    except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
        raise DiscordDeliveryError(str(exc)) from exc


def send_discord_bot_notification(
    *,
    channel_id: str,
    bot_token: str,
    new_jobs: list[JobListing],
    tailored_map: dict[str, AtsTailorResult] | None = None,
    chunk_delay_seconds: float = 1.0,
) -> bool:
    """Post LinkedIn job alerts with clickable ATS buttons to a Discord channel."""
    if not channel_id or not bot_token or not new_jobs:
        return False

    tailored_map = tailored_map or {}
    url = f"{DISCORD_API_BASE}/channels/{channel_id}/messages"
    delivered_ids: list[str] = []

    for i in range(0, len(new_jobs), _EMBEDS_PER_MESSAGE):
        if i > 0 and chunk_delay_seconds > 0:
            time.sleep(chunk_delay_seconds)
        chunk = new_jobs[i : i + _EMBEDS_PER_MESSAGE]
        payload: dict = {
            "embeds": [_build_job_embed(j, tailored_map.get(j.job_id)) for j in chunk],
            "components": build_job_components(chunk),
        }
        if i == 0:
            payload["content"] = f"**{len(new_jobs)} new LinkedIn listing(s) posted within 24 hours:**"

        try:
            discord_json_request(url, method="POST", payload=payload, bot_token=bot_token)
        except DiscordDeliveryError as exc:
            raise DiscordDeliveryError(
                str(exc),
                delivered_ids=delivered_ids,
                permanent=exc.permanent,
            ) from exc
        except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
            raise DiscordDeliveryError(str(exc), delivered_ids=delivered_ids) from exc

        delivered_ids.extend(j.job_id for j in chunk)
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
) -> dict[str, object]:
    """Deliver alerts via Discord bot and update the 24h Markdown digest."""
    results: dict[str, object] = {}

    if config.digest_path:
        digest = write_markdown_digest(config.digest_path, all_24h_jobs, tailored_map=tailored_map)
        results["digest"] = str(digest)

    if not new_jobs:
        return results

    if not config.discord_channel_id:
        results["discord"] = "skipped: notifications.discord_channel_id is not set"
        return results

    bot_token = os.environ.get(config.discord_token_env, "").strip()
    if not bot_token:
        results["discord"] = f"error: {config.discord_token_env} is not set"
        results["discord_permanent_error"] = True
        return results

    try:
        results["discord"] = send_discord_bot_notification(
            channel_id=config.discord_channel_id,
            bot_token=bot_token,
            new_jobs=new_jobs,
            tailored_map=tailored_map,
        )
        results["discord_delivered_ids"] = [j.job_id for j in new_jobs]
    except DiscordDeliveryError as exc:
        results["discord"] = f"error: {exc}"
        results["discord_delivered_ids"] = exc.delivered_ids
        if exc.permanent:
            results["discord_permanent_error"] = True

    return results
