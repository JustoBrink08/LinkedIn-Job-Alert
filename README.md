<div align="center">

![LinkedIn Job Alert Banner](assets/banner.svg)

<br/>

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-0A66C2?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![AgentReach](https://img.shields.io/badge/AgentReach-LinkedIn%20Channel-004182?style=for-the-badge)](https://github.com/Panniantong/Agent-Reach)
[![Antigravity Skill](https://img.shields.io/badge/Antigravity-Workspace%20Skill-057642?style=for-the-badge)](.agents/skills/linkedin-job-alert/SKILL.md)
[![ATS Compliant](https://img.shields.io/badge/ATS-Single--Column%20Audit-0A66C2?style=for-the-badge)](#ats-resume-tailoring)
[![Tests](https://img.shields.io/badge/Unit%20Tests-26%20Passing-057642?style=for-the-badge)](tests/)

**Catch LinkedIn internships & jobs within 24 hours of posting, filter out the noise, get Discord bot alerts, and generate an ATS-ready tailored resume for every match — with 3 simple commands.**

</div>

---

## How It Works

![LinkedIn Job Alert Pipeline](assets/workflow.svg)

1. **Search via AgentReach (`agent-reach`):** Runs read-only `agent-reach linkedin jobs` across your configured search profiles with 10-second search pacing and automatic stop-on-block handling (`NEED_LOGIN`, `NEED_SETUP`, `RATE_LIMITED`, `PLATFORM_BLOCKED`, `BUSY`, `NOT_INSTALLED`).
2. **Two-Pass Enrich & Filter to 24 Hours:** Pass 1 keeps listings passing cheap header/company/recency checks (allowing unknown-age and short snippets when `enrich_full_jd` is enabled). Unseen candidates are fetched in full via `agent-reach linkedin read` (paced up to 2s between reads; cached notified jobs reuse stored SQLite fields), and Pass 2 enforces strict `max_age_hours` (default `24`) and all role/keyword filters.
3. **Deduplicate & Notify:** Tracks seen LinkedIn job IDs in SQLite (`data/jobs.db`) so you never get alerted twice, posts LinkedIn-blue rich embeds to your Discord channel via a **Discord Bot** (`discord_channel_id` + `DISCORD_BOT_TOKEN`), and writes a live 24-hour digest to `alerts/latest_24h.md`.
4. **Tailor Your Resume for ATS:** Extracts and ranks buzzwords from each job description, aligns terminology without inventing experience, audits single-column ATS formatting, and saves `resume_ats.md`, `resume_ats.txt`, and `ats_report.md` under `tailored_resumes/`.

---

## Quick Start

### 1. Install

Requires **Python 3.11+** and [`agent-reach`](https://github.com/Panniantong/Agent-Reach). Zero third-party Python packages are required for core mode.

```bash
# Editable install (gives you the short `lja` command + `linkedin-job-alert`)
pip install -e .

# Optional: enable Gemini LLM resume rewriting (uses GEMINI_API_KEY or GOOGLE_API_KEY)
pip install -e ".[gemini]"
```

> Prefer not to install? Run `PYTHONPATH=src python3 -m linkedin_job_alert` anywhere you see `lja`.

### 2. Run Immediately (Auto-Setup on First Run)

```bash
lja
```

On the very first run from any directory, `lja` automatically creates `config.json` (from [`config.example.json`](config.example.json) or built-in defaults) and `resume.md` (from [`examples/resume.example.md`](examples/resume.example.md)), then checks LinkedIn, notifies you on new `<= 24h` matches, and tailors your resume. Edit `config.json` and `resume.md` anytime to customize.

### 3. Set Up Your Discord Bot (For Channel Notifications)

1. Create a bot in the [Discord Developer Portal](https://discord.com/developers/applications), copy its **Bot Token**, and invite it to your server with **Send Messages** & **Embed Links** permissions.
2. Enable Developer Mode in Discord, right-click your target channel → **Copy Channel ID**, and set `"discord_channel_id"` in `config.json`.
3. Export your bot token in your shell or add it to a local `.env` file (automatically loaded by `lja` for background/scheduled runs):
   ```bash
   export DISCORD_BOT_TOKEN="your-bot-token-here"
   # Or in .env:
   # DISCORD_BOT_TOKEN=your-bot-token-here
   ```

### 4. Connect AgentReach to LinkedIn (Recommended for Live 24h Feeds)

| Backend | Setup Needed | Best For |
| :--- | :--- | :--- |
| **`public-web`** *(default fallback)* | None | Quick testing with search-indexed public LinkedIn pages (may lag behind real-time postings) |
| **`opencli`** *(recommended)* | `agent-reach add linkedin` + `agent-reach login linkedin` | Real-time LinkedIn job search and accurate `<= 24h` results via your own browser session |

> **Read-Only Guarantee:** Following AgentReach's rules, this tool never auto-applies, messages recruiters, or touches your LinkedIn password/cookies.

---

## Simple Commands (Just 3!)

| Command | What It Does | Flags |
| :--- | :--- | :--- |
| **`lja`** *(or `lja run`)* | Check LinkedIn now, notify on new `<= 24h` matches, tailor resumes, print matches | `--watch`, `--every SECONDS`, `--dry-run`, `--json`, `--config PATH` |
| **`lja jobs`** | Show all matching listings posted within 24 hours | `--live` *(fresh fetch)*, `--json`, `--config PATH` |
| **`lja tailor <url-or-file>`** | Tailor your resume for one LinkedIn job URL or local JD file | `--resume PATH`, `--mode auto\|gemini\|deterministic`, `--config PATH` |

```bash
# 1. Check once, notify on new <=24h jobs, and auto-tailor resumes
lja

# Preview without saving state or notifying
lja --dry-run

# Watch continuously (polls every 30 min by default; stops on login/CAPTCHA block)
lja --watch
lja --watch --every 900

# 2. List all matching listings from the past 24 hours (cached or live)
lja jobs
lja jobs --live

# 3. Tailor your resume for a single LinkedIn URL or local job description file
lja tailor "https://www.linkedin.com/jobs/view/4434151279"
lja tailor job_description.txt --resume resume.md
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
- **Cache Consistency:** Running `lja jobs` re-applies your current `config.json` filters to cached 24h rows using their stored classification (`job_type`, `work_mode`, `experience_level`); running `lja jobs --live` uses the same two-pass enrichment + filtering pipeline as `lja`. If `base_resume_path` is missing during `lja`, ATS tailoring is skipped with a non-fatal warning (whereas `lja tailor` exits with code `2`, and AgentReach fetch errors exit with code `1`).

</details>

---

## ATS Resume Tailoring

Accepts clean **Markdown (`.md` / `.markdown`)** or **plain-text (`.txt`)** resumes and runs two tailoring modes via `ats.mode`:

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

- **Workspace Skill:** [`.agents/skills/linkedin-job-alert/SKILL.md`](.agents/skills/linkedin-job-alert/SKILL.md) teaches Antigravity to pair the `agent-reach` skill with `lja` / `linkedin-job-alert`.
- **Scheduled Alerts:** Use Antigravity's `/automation` command to run `lja` on a recurring schedule (hourly or daily) instead of keeping `--watch` running in a terminal.

---

## Generated Files & Project Layout

```text
├── .agents/skills/linkedin-job-alert/SKILL.md  # Antigravity workspace skill
├── assets/                                     # LinkedIn-themed README SVG graphics
├── examples/resume.example.md                  # ATS-compliant sample resume
├── config.example.json                         # Starter configuration template
├── src/linkedin_job_alert/
│   ├── models.py                               # Config, JobListing & ATS dataclasses
│   ├── config.py                               # JSON config loader & first-run workspace setup
│   ├── agent_reach_client.py                   # AgentReach CLI wrapper, pacing & normalizer
│   ├── recency.py                              # <= 24h timestamp & relative-time parser
│   ├── filters.py                              # Role classification, two-pass filters & scoring
│   ├── state.py                                # SQLite seen-jobs deduplication & cache
│   ├── notifier.py                             # Discord Bot REST embeds & Markdown digest
│   ├── ats_tailor.py                           # Buzzword matcher, Gemini/offline tailor & ATS audit
│   ├── pipeline.py                             # Search -> enrich -> filter -> notify -> tailor
│   └── cli.py                                  # 3-command CLI (`lja` / `linkedin-job-alert`)
└── tests/                                      # 26 unit tests (stdlib unittest)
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
