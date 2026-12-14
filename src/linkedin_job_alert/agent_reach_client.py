"""Subprocess client wrapping the AgentReach CLI (`agent-reach`)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from .models import AppConfig, JobListing
from .recency import extract_recency

_JOB_ID_RE = re.compile(r"/jobs/view/(?:[^/?#]+-)?(\d+)")
_TITLE_AT_RE = re.compile(
    r"^(?P<title>.+?)\s+at\s+(?P<company>.+?)(?:\s+[—–-]\s+(?P<location>.+?))?(?:\s*\|\s*LinkedIn.*)?$",
    re.I,
)
_HIRING_RE = re.compile(
    r"^(?P<company>.+?)\s+hiring\s+(?P<title>.+?)(?:\s+in\s+(?P<location>.+?))?(?:\s*\|\s*LinkedIn.*)?$",
    re.I,
)


class AgentReachError(RuntimeError):
    """Structured error raised when `agent-reach` returns ok=false or cannot run."""

    def __init__(self, code: str, message: str, hint: str | None = None):
        self.code = code
        self.message = message
        self.hint = hint
        detail = f"[{code}] {message}"
        if hint:
            detail += f" (Hint: {hint})"
        super().__init__(detail)


def extract_job_id(url: str) -> str:
    """Extract canonical LinkedIn numeric job ID or deterministic URL hash."""
    match = _JOB_ID_RE.search(url or "")
    if match:
        return match.group(1)
    clean_url = urlsplit(url or "").path or url
    return hashlib.sha256(clean_url.encode("utf-8")).hexdigest()[:12]


def _parse_title_company_location(item: dict[str, Any]) -> tuple[str, str, str]:
    raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
    raw_title = str(raw.get("title") or item.get("title") or "").strip()
    company = str(raw.get("company") or raw.get("companyName") or raw.get("company_name") or "").strip()
    location = str(raw.get("location") or "").strip()
    title = raw_title

    if not company and raw_title:
        m_at = _TITLE_AT_RE.match(raw_title)
        if m_at:
            title = m_at.group("title").strip()
            company = m_at.group("company").strip()
            if not location and m_at.group("location"):
                location = m_at.group("location").strip()
        else:
            m_hire = _HIRING_RE.match(raw_title)
            if m_hire:
                company = m_hire.group("company").strip()
                title = m_hire.group("title").strip()
                if not location and m_hire.group("location"):
                    location = m_hire.group("location").strip()

    title = re.sub(r"\s*\|\s*LinkedIn.*$", "", title, flags=re.I).strip()
    return title or "Untitled Role", company or "Unknown Company", location or "Unspecified"


def normalize_item(
    item: dict[str, Any],
    *,
    backend: str = "public-web",
    search_profile: str = "",
    now: datetime | None = None,
) -> JobListing:
    """Convert an AgentReach JSON item into a normalized JobListing."""
    url = str(item.get("url") or "").strip()
    raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
    text = str(item.get("text") or "").strip()
    title, company, location = _parse_title_company_location(item)
    posted_at, age_hours, age_text = extract_recency(
        published_at=item.get("published_at"),
        raw=raw,
        text=text,
        now=now,
    )
    return JobListing(
        job_id=extract_job_id(url or title),
        title=title,
        company=company,
        location=location,
        url=url,
        posted_at=posted_at,
        posted_age_text=age_text,
        age_hours=age_hours,
        description=text,
        backend=backend,
        search_profile=search_profile,
        raw=raw,
    )


def _parse_json_envelope(stdout: str) -> dict[str, Any]:
    """Parse AgentReach's single-line JSON response, ignoring any preamble lines."""
    for line in reversed([ln.strip() for ln in stdout.splitlines() if ln.strip()]):
        if line.startswith("{"):
            return json.loads(line)
    raise ValueError(f"Expected JSON output from agent-reach, got: {stdout[:200]!r}")


class AgentReachClient:
    """Invokes `agent-reach` CLI commands with polite spacing and structured errors."""

    def __init__(
        self,
        binary: str = "agent-reach",
        *,
        min_search_interval_seconds: float = 10.0,
        timeout_seconds: int = 90,
    ):
        self.binary = binary
        self.min_search_interval_seconds = max(0.0, float(min_search_interval_seconds))
        self.timeout_seconds = int(timeout_seconds)
        self._last_request_ts: float | None = None

    def _pace(self, interval_seconds: float) -> None:
        if self._last_request_ts is not None and interval_seconds > 0:
            remaining = interval_seconds - (time.monotonic() - self._last_request_ts)
            if remaining > 0:
                time.sleep(remaining)
        self._last_request_ts = time.monotonic()

    def resolve_binary(self) -> str:
        found = shutil.which(self.binary)
        if found:
            return found
        fallback = os.path.expanduser("~/.local/bin/agent-reach")
        if os.path.isfile(fallback) and os.access(fallback, os.X_OK):
            return fallback
        raise AgentReachError(
            "NOT_INSTALLED",
            f"Could not find `{self.binary}` on PATH.",
            "Install AgentReach or set agent_reach.binary in config.json.",
        )

    def _run(self, args: list[str], *, timeout: int | None = None) -> str:
        exe = self.resolve_binary()
        proc = subprocess.run(
            [exe, *args],
            capture_output=True,
            text=True,
            timeout=timeout or self.timeout_seconds,
            check=False,
        )
        if not proc.stdout.strip() and proc.returncode != 0:
            raise AgentReachError(
                "CLI_FAILED",
                proc.stderr.strip() or f"agent-reach exited with code {proc.returncode}",
            )
        return proc.stdout

    def _run_json(self, args: list[str], *, timeout: int | None = None) -> dict[str, Any]:
        stdout = self._run(args, timeout=timeout)
        try:
            payload = _parse_json_envelope(stdout)
        except ValueError as exc:
            raise AgentReachError("INVALID_OUTPUT", str(exc)) from exc

        if not payload.get("ok", False):
            err = payload.get("error") or {}
            raise AgentReachError(
                str(err.get("code") or "UNKNOWN_ERROR"),
                str(err.get("message") or "AgentReach returned ok=false"),
                err.get("hint"),
            )
        return payload

    def doctor(self) -> str:
        """Run `agent-reach doctor --text` to inspect channel readiness."""
        return self._run(["doctor", "--text"], timeout=20).strip()

    def search_linkedin_jobs(
        self,
        *,
        query: str,
        location: str = "",
        limit: int = 10,
        backend: str = "auto",
        search_profile: str = "",
        now: datetime | None = None,
    ) -> list[JobListing]:
        """Search LinkedIn jobs via `agent-reach linkedin jobs`."""
        self._pace(self.min_search_interval_seconds)

        args = ["linkedin", "jobs", query, "--limit", str(limit)]
        if location:
            args.extend(["--location", location])
        if backend and backend != "auto":
            args.extend(["--backend", backend])

        payload = self._run_json(args)
        used_backend = str(payload.get("backend") or backend or "public-web")
        items = payload.get("items") or []
        return [
            normalize_item(
                item,
                backend=used_backend,
                search_profile=search_profile or query,
                now=now,
            )
            for item in items
            if isinstance(item, dict)
        ]

    def read_linkedin_job(
        self,
        url: str,
        *,
        backend: str = "auto",
        now: datetime | None = None,
    ) -> JobListing | None:
        """Fetch full job details via `agent-reach linkedin read <url>`."""
        self._pace(min(self.min_search_interval_seconds, 2.0))
        args = ["linkedin", "read", url]
        if backend and backend != "auto":
            args.extend(["--backend", backend])
        payload = self._run_json(args)
        used_backend = str(payload.get("backend") or backend or "public-web")
        items = payload.get("items") or []
        if not items or not isinstance(items[0], dict):
            return None
        return normalize_item(items[0], backend=used_backend, now=now)


def client_from_config(cfg: AppConfig) -> AgentReachClient:
    """Construct an AgentReachClient from top-level AppConfig."""
    return AgentReachClient(
        binary=cfg.agent_reach.binary,
        min_search_interval_seconds=cfg.agent_reach.min_search_interval_seconds,
        timeout_seconds=cfg.agent_reach.timeout_seconds,
    )
