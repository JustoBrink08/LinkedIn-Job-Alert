# LinkedIn-Job-Alert

A LinkedIn internship & job alert program powered by the **AgentReach** (`agent-reach`) skill in Antigravity. It fetches LinkedIn listings posted within the last **24 hours**, applies customizable user filters, sends desktop notifications for newly posted roles, and tailors your resume to match each job's buzzwords while strictly meeting **ATS (Applicant Tracking System)** standards.

## Features

- **AgentReach Integration (`agent-reach`)**: Uses `agent-reach linkedin jobs` and `agent-reach linkedin read` (read-only), respects AgentReach rate-limit spacing (10s default between searches), and stops cleanly on `NEED_SETUP`, `NEED_LOGIN`, `RATE_LIMITED`, `PLATFORM_BLOCKED`, and `BUSY`.
- **Strict 24-Hour Window**: Parses ISO-8601 timestamps, Unix timestamps, date-only strings, and relative posting times (`"3 hours ago"`, `"30m ago"`, `"1 day ago"`, etc.) to surface listings posted within the past 24 hours.
- **Customizable Job Filters**:
  - Multiple search profiles (`query`, `location`, `limit`, `backend`)
  - Role / employment type (`internship`, `full_time`, `part_time`, `contract`)
  - Work mode (`remote`, `hybrid`, `onsite`)
  - Experience level (`internship`, `entry`, `mid`, `senior`) & `max_years_experience`
  - `required_keywords`, `any_keywords`, `exclude_keywords`, `exclude_title_keywords`
  - `include_companies` / `exclude_companies` & `min_match_score`
- **Notifications**:
  - Native macOS Notification Center alerts (`osascript`)
  - Always writes a 24-hour Markdown digest to `alerts/latest_24h.md`
- **ATS-Compliant Resume Tailoring**:
  - Reads `.md` and `.txt` resumes
  - Extracts and ranks job description buzzwords & acronyms
  - Supports **Gemini LLM mode** (via `google-genai` when `GEMINI_API_KEY` is set) and a zero-dependency **deterministic mode**
  - Enforces single-column ATS standards (no tables, images, or emojis; standard section headings; keyword match before/after score; keyword-stuffing & length checks)
  - Never fabricates experience — unverified JD keywords are separated into a verification checklist in `ats_report.md`

## Quick Start

### 1. Install (or run directly from `src/`)

```bash
# Editable install (recommended)
pip install -e .

# Optional extra for Gemini LLM tailoring:
pip install -e ".[gemini]"
```

You can also run without installing via `PYTHONPATH=src python3 -m linkedin_job_alert ...`.

### 2. Initialize Config & Sample Resume

```bash
linkedin-job-alert init
```

This creates `config.json` (from `config.example.json`) and `resume.md` (from `examples/resume.example.md`) and checks `agent-reach doctor --text`.

### 3. Configure AgentReach for LinkedIn (Recommended for Live 24h Results)

By default, `agent-reach` queries LinkedIn via `public-web` without requiring login, which works out of the box for indexed public listings. For live, up-to-the-minute LinkedIn search results:

```bash
agent-reach add linkedin
agent-reach login linkedin
```

Then set `"backend": "opencli"` (or keep `"auto"`) in `config.json`.

### 4. Customize `config.json`

Edit `config.json` to define your searches, filters, notifications, and ATS settings:
- `searches`: List of `{ "name", "query", "location", "limit", "backend" }`
- `filters`: `max_age_hours` (default `24`), `job_types`, `work_modes`, `experience_levels`, `max_years_experience`, `required_keywords`, `any_keywords`, `exclude_keywords`, `exclude_title_keywords`, `include_companies`, `exclude_companies`
- `ats.base_resume_path`: Path to your `.md` or `.txt` resume
- `ats.mode`: `"auto"` (uses Gemini if `GEMINI_API_KEY` is set, otherwise deterministic), `"gemini"`, or `"deterministic"`

## CLI Usage

```bash
# Run one check: fetch <=24h matching jobs, notify on new ones, and tailor resumes
linkedin-job-alert check

# Preview without writing DB, tailored files, or sending notifications
linkedin-job-alert check --dry-run

# List all matching listings posted within 24 hours (live refresh or cached DB)
linkedin-job-alert list-24h --refresh
linkedin-job-alert list-24h --json

# Watch continuously (polls every 30 minutes by default; stops on login/CAPTCHA block)
linkedin-job-alert watch --interval 1800

# Tailor your resume for one specific LinkedIn job URL or local JD file
linkedin-job-alert tailor --url "https://www.linkedin.com/jobs/view/4434151279" --resume resume.md
linkedin-job-alert tailor --jd-file job.txt --title "SWE Intern" --company "Acme" --resume resume.md

# Inspect AgentReach readiness & state stats
linkedin-job-alert status
```

## Using in Antigravity

This repository includes a project skill at [.agents/skills/linkedin-job-alert/SKILL.md](.agents/skills/linkedin-job-alert/SKILL.md) designed to work alongside Antigravity's `agent-reach` skill.

You can also use Antigravity's `/automation` command to schedule recurring `check` runs (for example, hourly or every morning) so Antigravity automatically fetches new 24h LinkedIn listings, notifies you, and generates ATS-tailored resumes under `tailored_resumes/`.

## Outputs

- `data/jobs.db`: SQLite database tracking seen jobs and notification state (prevents duplicate alerts)
- `alerts/latest_24h.md`: Markdown summary of all matching jobs posted within the last 24 hours
- `tailored_resumes/<company>_<role>_<job_id>/`:
  - `resume_ats.md`: ATS-compliant single-column Markdown resume
  - `resume_ats.txt`: Plain-text ATS copy-paste version
  - `ats_report.md`: Before/after match score, added buzzwords, unverified gaps, and ATS format audit
