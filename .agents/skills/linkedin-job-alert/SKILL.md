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

2. **Initialize if needed**:
   ```bash
   PYTHONPATH=src python3 -m linkedin_job_alert init
   ```
   Edit `config.json` to customize `searches` and `filters` (`job_types`, `work_modes`, `experience_levels`, `max_years_experience`, `required_keywords`, `any_keywords`, `exclude_keywords`, `exclude_title_keywords`, `include_companies`, `exclude_companies`), and point `ats.base_resume_path` to the user's resume (`.md`, `.txt`, or `.docx`).

3. **Check for new 24h listings, notify, and auto-tailor resumes**:
   ```bash
   PYTHONPATH=src python3 -m linkedin_job_alert check
   ```
   - Outputs matching jobs posted within 24 hours.
   - Sends configured notifications (macOS desktop banner, webhook, email) for unseen jobs.
   - Updates `alerts/latest_24h.md` and writes tailored ATS resumes + reports under `tailored_resumes/`.

4. **List all matching 24h jobs**:
   ```bash
   PYTHONPATH=src python3 -m linkedin_job_alert list-24h --refresh
   ```

5. **Tailor resume for a single LinkedIn URL**:
   ```bash
   PYTHONPATH=src python3 -m linkedin_job_alert tailor --url "https://www.linkedin.com/jobs/view/<id>" --resume resume.md
   ```

6. **Recurring Alerts in Antigravity**:
   - Users can run `PYTHONPATH=src python3 -m linkedin_job_alert watch --interval 1800` locally, **or** set up a scheduled Antigravity automation (`/automation`) that invokes `PYTHONPATH=src python3 -m linkedin_job_alert check` on a schedule.

## Notes on 24-Hour Freshness
- Without `agent-reach login linkedin`, `agent-reach` uses `public-web` (search-indexed pages, which may lag behind real-time LinkedIn postings and sometimes omit `published_at`).
- For real-time 24h LinkedIn listings, recommend that the user run `agent-reach add linkedin` and `agent-reach login linkedin`, then use `"backend": "opencli"` (or `"auto"`).
