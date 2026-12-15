---
name: linkedin-job-alert
description: >
  Monitor LinkedIn for internships and job listings posted within 24 hours using
  the AgentReach skill (`agent-reach`), apply user filters, notify on new postings,
  and tailor the user's resume to match job buzzwords while meeting ATS standards.
---

# LinkedIn Job Alert (AgentReach + ATS Tailor)

Use this skill alongside the `agent-reach` skill whenever the user wants to:
- Check or list LinkedIn internships/jobs posted in the last 24 hours
- Customize job filters (role type, work mode, experience level, keywords, companies)
- Watch for new LinkedIn postings and receive alerts
- Tailor their resume with ATS-compliant buzzwords for a specific LinkedIn job

## Workflow

1. **Follow `agent-reach` skill rules**:
   - Say `"用 agent-reach skill（linkedin 渠道）"` (or note the LinkedIn channel) when running AgentReach queries.
   - Read-only only: never auto-apply, message recruiters, or handle user credentials.
   - Never run `agent-reach add linkedin` or `agent-reach login linkedin` without user confirmation; if `NEED_LOGIN` or `NEED_SETUP` occurs, instruct the user to run `agent-reach add linkedin` / `agent-reach login linkedin` in their own browser.

2. **Run a check (auto-creates `config.json` & `resume.md` on first run)**:
   ```bash
   PYTHONPATH=src python3 -m linkedin_job_alert
   ```
   - Fetches matching jobs posted within 24 hours.
   - Sends Discord bot channel alerts (when `discord_channel_id` + `DISCORD_BOT_TOKEN` are set) for unseen jobs.
   - Updates `alerts/latest_24h.md` and writes tailored ATS resumes + reports under `tailored_resumes/`.
   - Customize `config.json` (`searches`, `filters`, `ats.base_resume_path`) and `resume.md` as needed.

3. **List all matching 24h jobs**:
   ```bash
   PYTHONPATH=src python3 -m linkedin_job_alert jobs --live
   ```

4. **Tailor resume for a single LinkedIn URL or JD file**:
   ```bash
   PYTHONPATH=src python3 -m linkedin_job_alert tailor "https://www.linkedin.com/jobs/view/<id>"
   ```

5. **Interactive Discord Bot (Button UI)**:
   - Start with `PYTHONPATH=src python3 -m linkedin_job_alert bot --watch` so the user can click **Check Now**, **24h Jobs**, **Tailor Resume**, **Filters**, **Auto-Watch**, and per-job **ATS Resume** buttons directly inside Discord, **or** set up a scheduled Antigravity `/automation` that runs `PYTHONPATH=src python3 -m linkedin_job_alert`.

## Notes on 24-Hour Freshness
- Without `agent-reach login linkedin`, `agent-reach` uses `public-web` (search-indexed pages, which may lag behind real-time LinkedIn postings and sometimes omit `published_at`).
- For real-time 24h LinkedIn listings, recommend that the user run `agent-reach add linkedin` and `agent-reach login linkedin`, then use `"backend": "opencli"` (or `"auto"`).
