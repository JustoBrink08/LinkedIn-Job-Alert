"""Command-line interface for LinkedIn Job Alert."""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import time
from pathlib import Path

from .agent_reach_client import AgentReachClient, AgentReachError
from .ats_tailor import format_ats_report, read_resume_text, tailor_resume
from .config import init_workspace, load_config
from .models import JobListing
from .pipeline import fetch_matching_24h_jobs, run_check_once
from .state import StateStore


def _print_jobs_table(jobs: list[JobListing | dict]) -> None:
    if not jobs:
        print("No matching jobs posted within the configured window.")
        return

    for idx, job in enumerate(jobs, start=1):
        if isinstance(job, dict):
            title = job["title"]
            company = job["company"]
            location = job["location"]
            age = job.get("posted_age_text") or "recent"
            score = job.get("match_score", 0.0)
            url = job["url"]
            jtype = job.get("job_type", "unknown")
            wmode = job.get("work_mode", "unknown")
        else:
            title = job.title
            company = job.company
            location = job.location
            age = job.posted_age_text or "recent"
            score = job.match_score
            url = job.url
            jtype = job.job_type
            wmode = job.work_mode

        print(f"{idx}. {title} @ {company}")
        print(f"   Location: {location} ({wmode}) | Type: {jtype} | Posted: {age} | Match: {score}%")
        print(f"   URL: {url}")


def _cmd_init(args: argparse.Namespace) -> int:
    created = init_workspace(
        config_dest=Path(args.config),
        resume_dest=Path(args.resume),
    )
    if created:
        print("Created:", ", ".join(created))
    else:
        print("Workspace already initialized (config and resume exist).")

    client = AgentReachClient()
    try:
        print("\nAgentReach status:")
        print(client.doctor())
    except AgentReachError as exc:
        print(f"\nAgentReach check warning: {exc}", file=sys.stderr)
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    if args.include_unknown_age:
        cfg.filters.include_unknown_age = True
    if args.backend:
        for s in cfg.searches:
            s.backend = args.backend

    summary = run_check_once(
        cfg,
        dry_run=args.dry_run,
        tailor_resumes=not args.no_tailor,
    )

    if args.json:
        payload = {
            "fetched_count": summary.fetched_count,
            "matched_24h_count": len(summary.matched_24h_jobs),
            "new_count": len(summary.new_jobs),
            "jobs_24h": [dataclasses.asdict(j) for j in summary.matched_24h_jobs],
            "new_jobs": [dataclasses.asdict(j) for j in summary.new_jobs],
            "tailored": {
                k: {
                    "output_dir": v.output_dir,
                    "files_written": v.files_written,
                    "match_score_before": v.match_score_before,
                    "match_score_after": v.match_score_after,
                    "audit_passed": v.audit.passed,
                }
                for k, v in summary.tailored_results.items()
            },
            "notifications": summary.notification_results,
            "errors": summary.errors,
        }
        print(json.dumps(payload, indent=2))
    else:
        print(
            f"Fetched {summary.fetched_count} listing(s) | "
            f"Matched (<= {cfg.filters.max_age_hours}h): {len(summary.matched_24h_jobs)} | "
            f"New alerts: {len(summary.new_jobs)}"
        )
        _print_jobs_table(summary.matched_24h_jobs)
        if summary.tailored_results:
            print("\nTailored ATS Resumes:")
            for res in summary.tailored_results.values():
                print(
                    f"  - {res.job_title} @ {res.company}: {res.output_dir} "
                    f"(ATS match {res.match_score_before}% -> {res.match_score_after}%, "
                    f"audit={'PASS' if res.audit.passed else 'CHECK'})"
                )
        if summary.errors:
            print("\nWarnings/Errors:", file=sys.stderr)
            for err in summary.errors:
                print(f"  - {err}", file=sys.stderr)

    return 1 if (summary.errors and not summary.matched_24h_jobs) else 0


def _cmd_list_24h(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    if args.include_unknown_age:
        cfg.filters.include_unknown_age = True

    if args.refresh:
        client = AgentReachClient(
            binary=cfg.agent_reach.binary,
            min_search_interval_seconds=cfg.agent_reach.min_search_interval_seconds,
            timeout_seconds=cfg.agent_reach.timeout_seconds,
        )
        _, jobs, errors = fetch_matching_24h_jobs(cfg, client)
        if args.json:
            print(json.dumps([dataclasses.asdict(j) for j in jobs], indent=2))
        else:
            print(f"Live 24h matching listings ({len(jobs)}):")
            _print_jobs_table(jobs)
            for err in errors:
                print(f"Warning: {err}", file=sys.stderr)
        return 0

    store = StateStore(cfg.db_path)
    rows = store.get_recent_24h_jobs(max_age_hours=cfg.filters.max_age_hours)
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        print(f"Cached 24h matching listings ({len(rows)}):")
        _print_jobs_table(rows)
    return 0


def _cmd_watch(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    interval = args.interval if args.interval is not None else cfg.poll_interval_seconds
    print(f"Watching LinkedIn every {interval}s via AgentReach (Ctrl+C to stop)...")
    try:
        while True:
            summary = run_check_once(cfg)
            print(
                f"[poll] fetched={summary.fetched_count} "
                f"matched_24h={len(summary.matched_24h_jobs)} "
                f"new={len(summary.new_jobs)}"
            )
            if summary.errors:
                for err in summary.errors:
                    print(f"[warn] {err}", file=sys.stderr)
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\nStopped watching.")
    return 0


def _cmd_tailor(args: argparse.Namespace) -> int:
    cfg = load_config(args.config) if Path(args.config).is_file() else load_config("config.example.json")
    if args.resume:
        cfg.ats.base_resume_path = args.resume
    if args.out_dir:
        cfg.ats.output_dir = args.out_dir
    if args.mode:
        cfg.ats.mode = args.mode

    base_resume = read_resume_text(cfg.ats.base_resume_path)

    if args.url:
        client = AgentReachClient(
            binary=cfg.agent_reach.binary,
            timeout_seconds=cfg.agent_reach.timeout_seconds,
        )
        job = client.read_linkedin_job(args.url, backend=args.backend or "auto")
        if job is None:
            print(f"Could not read job from {args.url}", file=sys.stderr)
            return 1
    elif args.jd_file:
        jd_text = Path(args.jd_file).read_text(encoding="utf-8")
        job = JobListing(
            job_id="custom",
            title=args.title or "Target Role",
            company=args.company or "Target Company",
            location=args.location or "Unspecified",
            url="",
            description=jd_text,
        )
    else:
        print("Provide either --url <linkedin-job-url> or --jd-file <path>.", file=sys.stderr)
        return 2

    result = tailor_resume(base_resume, job, cfg.ats, write_files=True)
    print(format_ats_report(result, job))
    print("Files written:")
    for path in result.files_written:
        print(f"  - {path}")
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    store = StateStore(cfg.db_path)
    stats = store.get_stats()
    print("Database stats:", json.dumps(stats, indent=2))
    print("\nConfigured search profiles:")
    for sp in cfg.searches:
        print(f"  - {sp.name}: query={sp.query!r}, location={sp.location!r}, limit={sp.limit}, backend={sp.backend}")
    client = AgentReachClient(binary=cfg.agent_reach.binary)
    try:
        print("\nAgentReach doctor:")
        print(client.doctor())
    except AgentReachError as exc:
        print(f"\nAgentReach warning: {exc}", file=sys.stderr)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="linkedin-job-alert",
        description="LinkedIn 24h internship/job alert & ATS resume tailor powered by AgentReach.",
    )
    parser.add_argument("--config", default="config.json", help="Path to JSON config file (default: config.json)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Create starter config.json and resume.md")
    p_init.add_argument("--resume", default="resume.md", help="Destination path for starter resume")
    p_init.set_defaults(func=_cmd_init)

    p_check = sub.add_parser("check", help="Run one check for <=24h jobs, notify, and tailor resumes")
    p_check.add_argument("--dry-run", action="store_true", help="Do not write DB, tailored files, or send notifications")
    p_check.add_argument("--no-tailor", action="store_true", help="Skip automatic ATS resume tailoring")
    p_check.add_argument("--include-unknown-age", action="store_true", help="Include listings whose timestamp is unavailable")
    p_check.add_argument("--backend", choices=["auto", "opencli", "public-web"], help="Override AgentReach backend")
    p_check.add_argument("--json", action="store_true", help="Emit JSON output")
    p_check.set_defaults(func=_cmd_check)

    p_list = sub.add_parser("list-24h", help="Show all matching jobs posted within 24 hours")
    p_list.add_argument("--refresh", action="store_true", help="Query AgentReach live instead of reading cached DB")
    p_list.add_argument("--include-unknown-age", action="store_true", help="Include listings with unknown posting time")
    p_list.add_argument("--json", action="store_true", help="Emit JSON output")
    p_list.set_defaults(func=_cmd_list_24h)

    p_watch = sub.add_parser("watch", help="Continuously poll LinkedIn for new matching jobs")
    p_watch.add_argument("--interval", type=int, help="Polling interval in seconds")
    p_watch.set_defaults(func=_cmd_watch)

    p_tailor = sub.add_parser("tailor", help="Tailor resume for a specific LinkedIn job URL or JD file")
    p_tailor.add_argument("--url", help="LinkedIn job URL (fetched via `agent-reach linkedin read`)")
    p_tailor.add_argument("--jd-file", help="Path to a local job description text/markdown file")
    p_tailor.add_argument("--title", help="Job title (used with --jd-file)")
    p_tailor.add_argument("--company", help="Company name (used with --jd-file)")
    p_tailor.add_argument("--location", help="Job location (used with --jd-file)")
    p_tailor.add_argument("--resume", help="Path to base resume (.md, .txt, .docx)")
    p_tailor.add_argument("--out-dir", help="Output directory for tailored resume files")
    p_tailor.add_argument("--mode", choices=["auto", "gemini", "deterministic"], help="Tailoring mode")
    p_tailor.add_argument("--backend", choices=["auto", "opencli", "public-web"], help="AgentReach backend")
    p_tailor.set_defaults(func=_cmd_tailor)

    p_status = sub.add_parser("status", help="Show AgentReach readiness, search config, and DB stats")
    p_status.set_defaults(func=_cmd_status)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)
