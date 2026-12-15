"""Streamlined CLI for LinkedIn Job Alert."""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import sys
import time
from pathlib import Path

from .agent_reach_client import AgentReachError, client_from_config
from .ats_tailor import format_ats_report, read_resume_text, tailor_resume
from .config import load_config
from .discord_bot import run_discord_bot
from .filters import filter_listings
from .models import JobListing
from .pipeline import STOP_ERROR_CODES, CheckSummary, fetch_matching_24h_jobs, run_check_once
from .state import StateStore

_COMMANDS = frozenset({"run", "jobs", "tailor", "bot"})


def _print_jobs(jobs: list[JobListing]) -> None:
    if not jobs:
        print("No matching jobs posted within 24 hours.")
        return
    for idx, job in enumerate(jobs, start=1):
        age = job.posted_age_text or "recent"
        print(f"{idx}. {job.title} @ {job.company}")
        print(f"   {job.location} ({job.work_mode}) | {job.job_type} | {age} | Match: {job.match_score}%")
        print(f"   {job.url}")


def _print_check_summary(summary: CheckSummary, max_age_hours: float, *, as_json: bool) -> None:
    if as_json:
        print(json.dumps({
            "fetched_count": summary.fetched_count,
            "matched_24h_count": len(summary.matched_24h_jobs),
            "new_count": len(summary.new_jobs),
            "first_run_suppressed": summary.first_run_suppressed,
            "jobs_24h": [dataclasses.asdict(j) for j in summary.matched_24h_jobs],
            "new_jobs": [dataclasses.asdict(j) for j in summary.new_jobs],
            "tailored": {
                k: {
                    "output_dir": v.output_dir,
                    "files_written": v.files_written,
                    "match_score_before": v.match_score_before,
                    "match_score_after": v.match_score_after,
                    "audit_passed": v.audit.passed,
                    "notes": v.notes,
                }
                for k, v in summary.tailored_results.items()
            },
            "notifications": summary.notification_results,
            "warnings": summary.warnings,
            "errors": summary.errors,
        }, indent=2))
        return

    alert_label = f"{len(summary.new_jobs)}" + (" (suppressed on first run)" if summary.first_run_suppressed else "")
    print(
        f"Fetched {summary.fetched_count} | "
        f"Matched (<= {max_age_hours:g}h): {len(summary.matched_24h_jobs)} | "
        f"New alerts: {alert_label}"
    )
    _print_jobs(summary.matched_24h_jobs)
    if summary.tailored_results:
        print("\nTailored ATS Resumes:")
        for res in summary.tailored_results.values():
            print(
                f"  - {res.job_title} @ {res.company}: {res.output_dir} "
                f"(ATS match {res.match_score_before}% -> {res.match_score_after}%, "
                f"audit={'PASS' if res.audit.passed else 'CHECK'})"
            )
    for msg in (*summary.warnings, *summary.errors):
        print(f"Warning: {msg}", file=sys.stderr)


def _cmd_run(args: argparse.Namespace) -> int:
    cfg = load_config(args.config, auto_init=True)
    if not args.watch:
        summary = run_check_once(cfg, dry_run=args.dry_run)
        _print_check_summary(summary, cfg.filters.max_age_hours, as_json=args.json)
        return 1 if (summary.fatal_error_code == "DISCORD_AUTH" or (summary.errors and not summary.matched_24h_jobs)) else 0

    interval = args.every if args.every is not None else cfg.poll_interval_seconds
    print(f"Watching LinkedIn every {interval}s via AgentReach (Ctrl+C to stop)...")
    try:
        while True:
            summary = run_check_once(cfg, dry_run=args.dry_run)
            print(
                f"[poll] fetched={summary.fetched_count} "
                f"matched_24h={len(summary.matched_24h_jobs)} "
                f"new={len(summary.new_jobs)}"
            )
            for msg in (*summary.warnings, *summary.errors):
                print(f"[warn] {msg}", file=sys.stderr)
            if summary.fatal_error_code in STOP_ERROR_CODES or summary.fatal_error_code == "DISCORD_AUTH":
                print(f"Stopping watch due to `{summary.fatal_error_code}`. Resolve and re-run.", file=sys.stderr)
                return 1
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\nStopped watching.")
    return 0


def _cmd_jobs(args: argparse.Namespace) -> int:
    cfg = load_config(args.config, auto_init=True)
    if args.live:
        _, jobs, errors, _ = fetch_matching_24h_jobs(cfg, client_from_config(cfg))
        label = "Live"
    else:
        cached = StateStore(cfg.db_path).get_recent_24h_jobs(max_age_hours=cfg.filters.max_age_hours)
        jobs = filter_listings(cached, cfg.filters, reclassify=False)
        errors = []
        label = "Cached"

    if args.json:
        print(json.dumps([dataclasses.asdict(j) for j in jobs], indent=2))
    else:
        print(f"{label} 24h matching listings ({len(jobs)}):")
        _print_jobs(jobs)
        for err in errors:
            print(f"Warning: {err}", file=sys.stderr)
    return 0


def _cmd_tailor(args: argparse.Namespace) -> int:
    cfg = load_config(args.config, auto_init=True)
    if args.resume:
        cfg.ats.base_resume_path = args.resume
    if args.mode:
        cfg.ats.mode = args.mode

    try:
        base_resume = read_resume_text(cfg.ats.base_resume_path)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    target = args.target.strip()
    if target.startswith(("http://", "https://")):
        try:
            job = client_from_config(cfg).read_linkedin_job(target, backend=cfg.agent_reach.backend)
        except AgentReachError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        if job is None:
            print(f"Could not read job from {target}", file=sys.stderr)
            return 1
    else:
        jd_path = Path(target)
        if not jd_path.is_file():
            print(f"Target must be a LinkedIn job URL or an existing file: {target}", file=sys.stderr)
            return 2
        file_id = hashlib.sha256(str(jd_path.resolve()).encode("utf-8")).hexdigest()[:8]
        job = JobListing(
            job_id=file_id,
            title=jd_path.stem.replace("-", " ").replace("_", " ").title(),
            company="Target Company",
            location="Unspecified",
            url="",
            description=jd_path.read_text(encoding="utf-8"),
        )

    result = tailor_resume(base_resume, job, cfg.ats, write_files=True)
    print(format_ats_report(result, job))
    print("Files written:")
    for path in result.files_written:
        print(f"  - {path}")
    return 0


def _cmd_bot(args: argparse.Namespace) -> int:
    return run_discord_bot(args.config, start_watching=args.watch)


def _normalize_argv(argv: list[str]) -> list[str]:
    """Default to `run` when the user invokes the CLI with no subcommand."""
    if any(tok in {"-h", "--help"} for tok in argv):
        return argv

    skip_next = False
    for tok in argv:
        if skip_next:
            skip_next = False
            continue
        if tok == "--config":
            skip_next = True
            continue
        if tok.startswith("--config="):
            continue
        if tok in _COMMANDS:
            return argv
    return ["run", *argv]


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default=argparse.SUPPRESS, help="Config file path (default: config.json)")

    parser = argparse.ArgumentParser(
        prog="lja",
        parents=[common],
        description="LinkedIn 24h job alerts & ATS resume tailor (powered by AgentReach). Defaults to `run`.",
    )
    parser.set_defaults(config="config.json")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", parents=[common], help="Check <=24h jobs, notify, and tailor resumes (default)")
    p_run.add_argument("--watch", action="store_true", help="Keep polling continuously on an interval")
    p_run.add_argument("--every", type=int, help="Polling interval in seconds when --watch is set")
    p_run.add_argument("--dry-run", action="store_true", help="Preview without saving state or sending alerts")
    p_run.add_argument("--json", action="store_true", help="Emit JSON output")
    p_run.set_defaults(func=_cmd_run)

    p_jobs = sub.add_parser("jobs", parents=[common], help="Show all matching jobs posted within 24 hours")
    p_jobs.add_argument("--live", action="store_true", help="Query AgentReach live instead of cached results")
    p_jobs.add_argument("--json", action="store_true", help="Emit JSON output")
    p_jobs.set_defaults(func=_cmd_jobs)

    p_tailor = sub.add_parser("tailor", parents=[common], help="Tailor your resume for a LinkedIn job URL or local JD file")
    p_tailor.add_argument("target", help="LinkedIn job URL or path to a local job description file")
    p_tailor.add_argument("--resume", help="Override base resume path (.md or .txt)")
    p_tailor.add_argument("--mode", choices=["auto", "gemini", "deterministic"], help="Tailoring mode")
    p_tailor.set_defaults(func=_cmd_tailor)

    p_bot = sub.add_parser("bot", parents=[common], help="Run interactive Discord bot with clickable buttons")
    p_bot.add_argument("--watch", action="store_true", help="Start with Auto-Watch polling enabled")
    p_bot.set_defaults(func=_cmd_bot)

    return parser


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    args = build_parser().parse_args(_normalize_argv(raw_argv))
    return args.func(args)
