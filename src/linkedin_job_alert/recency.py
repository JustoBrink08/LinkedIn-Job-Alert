"""Posting recency parsing and 24-hour window filtering."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from .models import JobListing

_RELATIVE_PATTERNS: list[tuple[re.Pattern[str], float]] = [
    (re.compile(r"\b(?:just\s*now|moments?\s*ago|today)\b", re.I), 0.0),
    (re.compile(r"刚刚|今天"), 0.0),
    (re.compile(r"\b(\d+)\s*(?:seconds?|secs?|s)\s*ago\b", re.I), 1.0 / 3600.0),
    (re.compile(r"\b(\d+)\s*(?:minutes?|mins?|m)\s*ago\b", re.I), 1.0 / 60.0),
    (re.compile(r"(\d+)\s*分钟前"), 1.0 / 60.0),
    (re.compile(r"\b(\d+)\s*(?:hours?|hrs?|h)\s*ago\b", re.I), 1.0),
    (re.compile(r"(\d+)\s*小时前"), 1.0),
    (re.compile(r"\b(\d+)\s*(?:days?|d)\s*ago\b", re.I), 24.0),
    (re.compile(r"(\d+)\s*天前"), 24.0),
    (re.compile(r"\byesterday\b|昨天", re.I), 24.0),
    (re.compile(r"\b(\d+)\s*(?:weeks?|wks?|w)\s*ago\b", re.I), 24.0 * 7.0),
    (re.compile(r"(\d+)\s*周前"), 24.0 * 7.0),
    (re.compile(r"\b(\d+)\s*(?:months?|mos?)\s*ago\b", re.I), 24.0 * 30.0),
    (re.compile(r"(\d+)\s*个?月前"), 24.0 * 30.0),
    # Compact formats sometimes returned by scrapers, e.g. "5h", "1d", "30m"
    (re.compile(r"^\s*(?:reposted\s+|posted\s+)?(\d+)\s*m\s*$", re.I), 1.0 / 60.0),
    (re.compile(r"^\s*(?:reposted\s+|posted\s+)?(\d+)\s*h\s*$", re.I), 1.0),
    (re.compile(r"^\s*(?:reposted\s+|posted\s+)?(\d+)\s*d\s*$", re.I), 24.0),
]


def _parse_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        ts = float(value)
        if ts > 1e12:  # milliseconds
            ts /= 1000.0
        if ts <= 0:
            return None
        return datetime.fromtimestamp(ts, tz=timezone.utc)

    text = str(value).strip()
    if not text or text.upper() in {"N/A", "NONE", "NULL"}:
        return None

    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _parse_relative_hours(text: str) -> tuple[float, str] | None:
    cleaned = re.sub(r"\b(?:reposted|posted)\b", "", text, flags=re.I).strip()
    for pattern, unit_hours in _RELATIVE_PATTERNS:
        match = pattern.search(cleaned)
        if not match:
            continue
        if match.lastindex:
            qty = float(match.group(1))
            return qty * unit_hours, match.group(0).strip()
        return unit_hours, match.group(0).strip()
    return None


def extract_recency(
    *,
    published_at: Any = None,
    raw: dict[str, Any] | None = None,
    text: str = "",
    now: datetime | None = None,
) -> tuple[str | None, float | None, str | None]:
    """Extract (posted_at_iso, age_hours, posted_age_text) from AgentReach fields."""
    ref_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    raw = raw or {}

    candidate_values: list[Any] = [published_at]
    source = raw.get("source") if isinstance(raw.get("source"), dict) else {}
    for container in (raw, source):
        for key in ("published_at", "published", "created_at", "posted_at", "created_utc", "time", "date"):
            if key in container:
                candidate_values.append(container[key])

    for val in candidate_values:
        dt = _parse_datetime(val)
        if dt is not None:
            age_hours = max(0.0, (ref_now - dt).total_seconds() / 3600.0)
            age_label = _format_age_label(age_hours)
            return dt.isoformat().replace("+00:00", "Z"), round(age_hours, 2), age_label

    # Fallback: check relative time strings in metadata fields first, then job header text.
    relative_candidates: list[str] = []
    for container in (raw, source):
        for key in ("relative_time", "posted_text", "time_ago", "posted_at", "time", "date"):
            val = container.get(key)
            if isinstance(val, str) and val.strip():
                relative_candidates.append(val)

    header_lines = [line.strip() for line in (text or "").splitlines()[:20] if line.strip()]
    relative_candidates.extend(header_lines)

    for candidate in relative_candidates:
        parsed = _parse_relative_hours(candidate)
        if parsed is not None:
            age_hours, age_label = parsed
            approx_dt = ref_now - timedelta(hours=age_hours)
            return approx_dt.isoformat().replace("+00:00", "Z"), round(age_hours, 2), age_label

    return None, None, None


def _format_age_label(age_hours: float) -> str:
    if age_hours < 1.0:
        mins = max(1, int(round(age_hours * 60)))
        return f"{mins}m ago"
    if age_hours < 48.0:
        return f"{int(round(age_hours))}h ago"
    days = int(round(age_hours / 24.0))
    return f"{days}d ago"


def is_within_window(
    listing: JobListing,
    *,
    max_age_hours: float = 24.0,
    include_unknown_age: bool = False,
) -> bool:
    """Return True if a listing falls within the configured posting window."""
    if listing.age_hours is None:
        return include_unknown_age
    return listing.age_hours <= max_age_hours
