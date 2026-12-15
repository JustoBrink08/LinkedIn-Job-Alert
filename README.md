<div align="center">

![LinkedIn Job Alert Banner](assets/banner.svg)

<br/>

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-0A66C2?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![AgentReach](https://img.shields.io/badge/AgentReach-LinkedIn-004182?style=for-the-badge)](https://github.com/Panniantong/Agent-Reach)
[![Discord Bot](https://img.shields.io/badge/Alerts-Discord%20Bot-057642?style=for-the-badge)](#how-to-use)
[![Tests](https://img.shields.io/badge/Unit%20Tests-30%20Passing-057642?style=for-the-badge)](tests/)

**Get Discord alerts for LinkedIn internships & jobs posted in the last 24 hours, filter by role, and auto-tailor an ATS resume for each match.**

</div>

---

## How to Use

### 1. Install
Requires **Python 3.11+** and [`agent-reach`](https://github.com/Panniantong/Agent-Reach).

```bash
pip install -e ".[discord]"
# Optional: Gemini AI resume rewriting (uses GEMINI_API_KEY)
pip install -e ".[gemini]"
```

*(Without installing, use `PYTHONPATH=src python3 -m linkedin_job_alert` instead of `lja`.)*

### 2. Run Once (Creates `config.json` & `resume.md`)
```bash
lja
```

### 3. Connect Discord & LinkedIn
- **Discord Bot:** Create a bot in the [Discord Developer Portal](https://discord.com/developers/applications) (`Send Messages`, `Embed Links`, `Attach Files`), set `"discord_channel_id"` in `config.json`, and put your token in `.env`:
  ```env
  DISCORD_BOT_TOKEN=your-bot-token
  ```
- **Live 24h LinkedIn Feed (Recommended):**
  ```bash
  agent-reach add linkedin
  agent-reach login linkedin
  ```
- **Your Resume:** Replace `resume.md` with your own `.md` or `.txt` resume.

### 4. Start the Discord Bot (Click Buttons Instead of Typing Commands)
```bash
lja bot            # Posts Control Panel buttons in your Discord channel
lja bot --watch    # Same, with Auto-Watch polling enabled on startup
```

Inside Discord, click **Check Now**, **24h Jobs**, **Tailor Resume**, **Filters**, **Auto-Watch**, or **ATS · Company** on any job alert to download tailored resumes directly in Discord.

<details>
<summary>CLI commands (if running without the Discord UI)</summary>

| Command | Action | Flags |
| :--- | :--- | :--- |
| `lja` | Check `<= 24h` jobs, alert Discord, tailor resumes | `--watch`, `--every SEC`, `--dry-run`, `--json`, `--config PATH` |
| `lja bot` | Interactive Discord bot with clickable buttons | `--watch`, `--config PATH` |
| `lja jobs` | List all matching jobs from the last 24 hours | `--live`, `--json`, `--config PATH` |
| `lja tailor <url-or-file>` | Tailor your resume for one job URL or `.txt`/`.md` file | `--resume PATH`, `--mode auto\|gemini\|deterministic`, `--config PATH` |

</details>

---

## Pipeline & Filters

![LinkedIn Job Alert Pipeline](assets/workflow.svg)

Customize `searches` and `filters` in `config.json`:

- `max_age_hours`: `24` (`include_unknown_age: false` for strict 24h)
- `job_types`: `["internship"]`, `["full_time"]`, `["part_time"]`, `["contract"]`
- `work_modes`: `["remote"]`, `["hybrid"]`, `["onsite"]`
- `experience_levels`: `["internship"]`, `["entry"]`, `["mid"]`, `["senior"]`
- `max_years_experience`: e.g. `2`
- `required_keywords`, `any_keywords`, `exclude_title_keywords`, `exclude_keywords`
- `include_companies`, `exclude_companies`, `min_match_score`

**Outputs:** `data/jobs.db` (dedup cache), `alerts/latest_24h.md` (24h summary), `tailored_resumes/<company>_<role>_<id>/` (`resume_ats.md`, `resume_ats.txt`, `ats_report.md`).

**Antigravity:** Includes [`.agents/skills/linkedin-job-alert/SKILL.md`](.agents/skills/linkedin-job-alert/SKILL.md) and works with `/automation` for scheduled checks.

**Tests:** `python3 -W error::ResourceWarning -m unittest discover -s tests -q`
