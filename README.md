<div align="center">

![LinkedIn Job Alert Banner](assets/banner.svg)

<br/>

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-0A66C2?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![AgentReach](https://img.shields.io/badge/AgentReach-LinkedIn%20Channel-004182?style=for-the-badge)](https://github.com/Panniantong/Agent-Reach)
[![Antigravity Skill](https://img.shields.io/badge/Antigravity-Workspace%20Skill-057642?style=for-the-badge)](.agents/skills/linkedin-job-alert/SKILL.md)
[![ATS Compliant](https://img.shields.io/badge/ATS-Single--Column%20Audit-0A66C2?style=for-the-badge)](#ats-resume-tailoring)
[![Tests](https://img.shields.io/badge/Unit%20Tests-22%20Passing-057642?style=for-the-badge)](tests/)

**Catch LinkedIn internships & jobs within 24 hours of posting, filter out the noise, get desktop alerts, and generate an ATS-ready tailored resume for every match.**

</div>

---

## How It Works

![LinkedIn Job Alert Pipeline](assets/workflow.svg)

1. **Search via AgentReach (`agent-reach`):** Runs read-only `agent-reach linkedin jobs` across your configured search profiles with 10-second pacing between searches and automatic stop-on-block handling (`NEED_LOGIN`, `NEED_SETUP`, `RATE_LIMITED`, `PLATFORM_BLOCKED`, `BUSY`).
2. **Enrich & Filter to 24 Hours:** If `enrich_full_jd` is enabled, listings whose search snippets lack timestamps are kept through pass 1, fetched in full via `agent-reach linkedin read`, and then strictly filtered by `max_age_hours` (default `24`) and your custom filters.
3. **Deduplicate & Notify:** Tracks seen LinkedIn job IDs in SQLite (`data/jobs.db`) so you never get alerted twice, sends native macOS Notification Center banners (`osascript`), and writes a live 24-hour digest to `alerts/latest_24h.md`.
4. **Tailor Your Resume for ATS:** Extracts and ranks buzzwords from each job description, aligns terminology without inventing experience, audits single-column ATS formatting, and saves `resume_ats.md`, `resume_ats.txt`, and `ats_report.md` under `tailored_resumes/`.

---

## Quick Start

### 1. Install

Requires **Python 3.11+** and [`agent-reach`](https://github.com/Panniantong/Agent-Reach). Zero third-party Python packages are required for core mode.

```bash
# Editable install (exposes the `linkedin-job-alert` command)
pip install -e .

# Optional: enable Gemini LLM resume rewriting (uses GEMINI_API_KEY or GOOGLE_API_KEY)
pip install -e ".[gemini]"
```

> Prefer not to install? Prefix any command with `PYTHONPATH=src python3 -m linkedin_job_alert ...`.

### 2. Initialize Config & Sample Resume

```bash
linkedin-job-alert init
```

This creates `config.json` (from [`config.example.json`](config.example.json)) and `resume.md` (from [`examples/resume.example.md`](examples/resume.example.md)), then runs `agent-reach doctor --text` to verify channel status.

### 3. Connect AgentReach to LinkedIn (Recommended for Live 24h Feeds)

| Backend | Setup Needed | Best For |
| :--- | :--- | :--- |
| **`public-web`** *(default fallback)* | None | Quick testing with search-indexed public LinkedIn pages (may lag behind real-time postings) |
| **`opencli`** *(recommended)* | `agent-reach add linkedin` + `agent-reach login linkedin` | Real-time LinkedIn job search and accurate `<= 24h` results via your own browser session |

> **Read-Only Guarantee:** Following AgentReach's rules, this tool never auto-applies, messages recruiters, or touches your LinkedIn password/cookies.

---

## CLI Commands

| Command | Description | Useful Flags |
| :--- | :--- | :--- |
| `linkedin-job-alert init` | Create starter `config.json` & `resume.md` and check `agent-reach` | `--resume PATH` |
| `linkedin-job-alert check` | Fetch `<= 24h` matches, notify on unseen jobs, and tailor resumes | `--dry-run`, `--no-tailor`, `--include-unknown-age`, `--backend`, `--json` |
| `linkedin-job-alert list-24h` | Show all matching jobs posted within 24 hours | `--refresh` *(live)*, `--include-unknown-age`, `--json` |
| `linkedin-job-alert watch` | Poll continuously on an interval; stops cleanly on login/CAPTCHA block | `--interval SECONDS` |
| `linkedin-job-alert tailor` | Tailor your resume for one LinkedIn URL or local job description file | `--url URL`, `--jd-file PATH`, `--title`, `--company`, `--resume`, `--mode` |
| `linkedin-job-alert status` | Show SQLite stats, configured search profiles, and `agent-reach doctor` | — |

```bash
# Check once for <=24h matches without saving state or notifying
linkedin-job-alert check --dry-run

# Refresh and print all matching listings from the past 24 hours as JSON
linkedin-job-alert list-24h --refresh --json

# Watch every 30 minutes (exits automatically if LinkedIn requires login or verification)
linkedin-job-alert watch --interval 1800

# Tailor your resume for a single LinkedIn posting
linkedin-job-alert tailor --url "https://www.linkedin.com/jobs/view/4434151279" --resume resume.md
```

---

## Customizing Searches & Filters (`config.json`)

Edit `searches` and `filters` in `config.json` to target exact roles:

| Setting | What It Controls | Example |
| :--- | :--- | :--- |
| `searches` | List of `{ name, query, location, limit, backend }` queries | `"Software Engineer Intern"` in `"United States"` |
| `max_age_hours` | Maximum job age in hours | `24` |
| `include_unknown_age` | Keep listings whose timestamp cannot be parsed | `false` *(strict 24h)* |
| `job_types` | Filter classified role types | `["internship"]`, `["full_time", "contract"]` |
| `work_modes` | Filter work arrangement | `["remote", "hybrid"]` |
| `experience_levels` | Filter seniority (`internship`, `entry`, `mid`, `senior`) | `["internship", "entry"]` |
| `max_years_experience` | Reject listings requiring more than `N` years | `2` |
| `required_keywords` | Every keyword must appear in the posting | `["Python"]` |
| `any_keywords` | At least one keyword must match (also drives match %) | `["Python", "TypeScript", "SQL", "PyTorch"]` |
| `exclude_title_keywords` | Exclude roles if these appear in the title | `["Senior", "Staff", "Manager"]` |
| `exclude_keywords` | Exclude roles mentioning these terms anywhere | `["unpaid", "volunteer"]` |
| `include_companies` / `exclude_companies` | Company allowlist / blocklist | `[]` |
| `min_match_score` | Minimum `0–100` keyword match score to pass | `25.0` |

<details>
<summary><strong>How 24-Hour Recency &amp; Classification Work</strong></summary>

- **Timestamp Precision:** Parses ISO-8601, Unix seconds/milliseconds, and English/Chinese relative phrases (`"2 hours ago"`, `"Reposted 4 hours ago"`, `"30m ago"`, `"1 day ago"`, `"5小时前"`). Relative header text takes precedence over date-only `YYYY-MM-DD` strings so afternoon US postings aren't prematurely aged out at midnight UTC.
- **Role Classification:** `internship`, `contract`, and `part_time` are inferred from the job title and structured `raw` employment metadata (so a `"Senior Backend Engineer"` description mentioning *"mentor interns"* won't be misclassified as an internship). `years_required` uses the highest stated requirement in the description.
- **Cache Consistency:** Running `list-24h` without `--refresh` re-applies your current `config.json` filters to cached 24h rows; running `list-24h --refresh` uses the same enrichment + filtering pipeline as `check`.

</details>

---

## ATS Resume Tailoring

Accepts clean **Markdown (`.md`)** or **plain-text (`.txt`)** resumes and runs two tailoring modes via `ats.mode`:

- **`auto` *(default)*:** Uses **Gemini** (`google-genai` + `GEMINI_API_KEY` / `GOOGLE_API_KEY`) to tailor your `Summary`, `Skills`, and existing bullets without fabricating employers, dates, or skills; falls back to **deterministic** mode (noting any API error in `ats_report.md`).
- **`deterministic`:** Zero-dependency offline mode that aligns synonyms (e.g., `Postgres` → `PostgreSQL`, `JS` → `JavaScript`, `OOP` → `Object-Oriented Design`, `CI CD` → `CI/CD`) and updates your `Summary` and `Skills` using verified terms only.
- **`gemini`:** Requires Gemini tailoring and raises an explicit error if the API key is missing or the call fails.

### ATS Standards Enforced

Every tailored resume is checked by `audit_ats_compliance` before saving:
- Single-column Markdown & plain text only — **flags Markdown/HTML tables, images, and emojis**
- Verifies standard section headings (`Skills`, `Experience`, `Education`) and contact email
- Flags excessive length (`> 1,100` words) and keyword stuffing (`> 6` repeats of a JD keyword)
- Computes **before → after** JD keyword match % and separates unverified JD gaps into a `Missing JD Buzzwords (Verify Experience Before Adding)` checklist inside `ats_report.md`

---

## Using in Antigravity

- **Workspace Skill:** [`.agents/skills/linkedin-job-alert/SKILL.md`](.agents/skills/linkedin-job-alert/SKILL.md) teaches Antigravity to pair the `agent-reach` skill with this CLI.
- **Scheduled Alerts:** Use Antigravity's `/automation` command to run `linkedin-job-alert check` on a recurring schedule (hourly or daily) instead of leaving `watch` running in a terminal.

---

## Generated Files & Project Layout

```text
├── .agents/skills/linkedin-job-alert/SKILL.md  # Antigravity workspace skill
├── assets/                                     # LinkedIn-themed README SVG graphics
├── examples/resume.example.md                  # ATS-compliant sample resume
├── config.example.json                         # Starter configuration template
├── src/linkedin_job_alert/
│   ├── agent_reach_client.py                   # AgentReach CLI wrapper & normalizer
│   ├── recency.py                              # <= 24h timestamp & relative-time parser
│   ├── filters.py                              # Role classification, filters & scoring
│   ├── state.py                                # SQLite seen-jobs deduplication
│   ├── notifier.py                             # macOS Notification Center & Markdown digest
│   ├── ats_tailor.py                           # Buzzword matcher, Gemini/offline tailor & ATS audit
│   ├── pipeline.py                             # Search -> enrich -> filter -> notify -> tailor
│   └── cli.py                                  # CLI entrypoints
└── tests/                                      # 22 unit tests (stdlib unittest)
```

Runtime outputs (git-ignored):
- `data/jobs.db` — SQLite store of seen LinkedIn postings and notification timestamps
- `alerts/latest_24h.md` — Markdown digest of all matching roles posted in the last 24 hours
- `tailored_resumes/<company>_<role>_<job_id>/` — `resume_ats.md`, `resume_ats.txt`, and `ats_report.md`

---

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```
