"""Interactive Discord Bot (Gateway v10) with clickable buttons and modals."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
from pathlib import Path

from .agent_reach_client import AgentReachError, client_from_config
from .ats_tailor import read_resume_text, tailor_resume
from .config import load_config, update_config_filters
from .filters import filter_listings
from .models import AppConfig, JobListing
from .notifier import (
    DISCORD_API_BASE,
    DiscordDeliveryError,
    _clamp,
    build_control_panel_payload,
    discord_json_request,
    discord_multipart_request,
)
from .pipeline import STOP_ERROR_CODES, run_check_once
from .state import StateStore


def _split_csv(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def _modal_input(
    custom_id: str,
    label: str,
    *,
    value: str = "",
    style: int = 1,
    required: bool = False,
    placeholder: str | None = None,
) -> dict:
    comp: dict = {
        "type": 4,
        "custom_id": custom_id,
        "label": label,
        "style": style,
        "required": required,
    }
    if value.strip():
        comp["value"] = value[:4000]
    if placeholder:
        comp["placeholder"] = placeholder
    return {"type": 1, "components": [comp]}


def _modal_values(data: dict) -> dict[str, str]:
    values: dict[str, str] = {}
    for row in data.get("components") or []:
        for comp in row.get("components") or []:
            cid = comp.get("custom_id")
            if cid:
                values[str(cid)] = str(comp.get("value") or "")
    return values


class DiscordBotRunner:
    """Runs an interactive Discord bot with Control Panel & per-job ATS buttons."""

    def __init__(self, config_path: str | Path, *, start_watching: bool = False):
        self.config_path = Path(config_path)
        self.cfg: AppConfig = load_config(self.config_path, auto_init=True)
        self.watching = start_watching
        self._panel_posted = False
        self._panel_message_id: str | None = None
        self._check_lock = asyncio.Lock()
        self._watch_task: asyncio.Task | None = None

    @property
    def bot_token(self) -> str:
        return os.environ.get(self.cfg.notifications.discord_token_env, "").strip()

    @property
    def channel_id(self) -> str:
        return self.cfg.notifications.discord_channel_id.strip()

    def _reload(self) -> AppConfig:
        self.cfg = load_config(self.config_path)
        return self.cfg

    async def _post_channel(self, payload: dict) -> dict:
        return await asyncio.to_thread(
            discord_json_request,
            f"{DISCORD_API_BASE}/channels/{self.channel_id}/messages",
            method="POST",
            payload=payload,
            bot_token=self.bot_token,
        )

    async def _callback(self, interaction_id: str, token: str, payload: dict) -> None:
        await asyncio.to_thread(
            discord_json_request,
            f"{DISCORD_API_BASE}/interactions/{interaction_id}/{token}/callback",
            method="POST",
            payload=payload,
        )

    async def _edit_original(self, app_id: str, token: str, payload: dict, files: list[str] | None = None) -> None:
        url = f"{DISCORD_API_BASE}/webhooks/{app_id}/{token}/messages/@original"
        if files:
            await asyncio.to_thread(
                discord_multipart_request,
                url,
                method="PATCH",
                payload=payload,
                file_paths=files,
            )
        else:
            await asyncio.to_thread(discord_json_request, url, method="PATCH", payload=payload)

    async def _run_guarded_check(self) -> tuple[object, str | None]:
        async with self._check_lock:
            cfg = self._reload()
            summary = await asyncio.to_thread(run_check_once, cfg)
            return summary, summary.fatal_error_code

    async def _watch_loop(self) -> None:
        while self.watching:
            cfg = self._reload()
            summary, fatal_code = await self._run_guarded_check()
            print(
                f"[bot-watch] fetched={summary.fetched_count} "
                f"matched_24h={len(summary.matched_24h_jobs)} new={len(summary.new_jobs)}"
            )
            for msg in (*summary.warnings, *summary.errors):
                print(f"[bot-watch warn] {msg}", file=sys.stderr)
            if fatal_code in STOP_ERROR_CODES or fatal_code == "DISCORD_AUTH":
                self.watching = False
                try:
                    await self._post_channel({
                        "content": f"⚠️ Auto-Watch paused due to `{fatal_code}`. Resolve and click **Auto-Watch** again."
                    })
                    if self._panel_message_id:
                        await asyncio.to_thread(
                            discord_json_request,
                            f"{DISCORD_API_BASE}/channels/{self.channel_id}/messages/{self._panel_message_id}",
                            method="PATCH",
                            payload=build_control_panel_payload(
                                watching=False, interval_seconds=cfg.poll_interval_seconds
                            ),
                            bot_token=self.bot_token,
                        )
                except Exception:
                    pass
                return
            await asyncio.sleep(max(30, cfg.poll_interval_seconds))

    def _ensure_watch_task(self) -> None:
        if self.watching and (self._watch_task is None or self._watch_task.done()):
            self._watch_task = asyncio.create_task(self._watch_loop())
        elif not self.watching and self._watch_task is not None and not self._watch_task.done():
            self._watch_task.cancel()

    def _tailor_for_job_id(self, job_id: str) -> tuple[str, list[str]]:
        cfg = self._reload()
        store = StateStore(cfg.db_path)
        job = store.get_job_by_id(job_id)
        if job is None:
            return f"Job `{job_id}` was not found in the local cache. Run **Check Now** first.", []

        cached_dir = store.get_tailored_dir(job_id)
        if cached_dir:
            existing = [Path(cached_dir) / name for name in ("resume_ats.md", "resume_ats.txt", "ats_report.md")]
            if all(p.is_file() for p in existing):
                return f"**{job.title} @ {job.company}**\nUsing cached tailored ATS resume files:", [str(p) for p in existing]

        if job.url and len(job.description) < 300:
            try:
                full = client_from_config(cfg).read_linkedin_job(job.url, backend=cfg.agent_reach.backend)
                if full and len(full.description) > len(job.description):
                    job.description = full.description
            except AgentReachError:
                pass
        base_resume = read_resume_text(cfg.ats.base_resume_path)
        res = tailor_resume(base_resume, job, cfg.ats, write_files=True)
        if res.output_dir:
            store.mark_notified(job.job_id, tailored_dir=res.output_dir)
        msg = (
            f"**{job.title} @ {job.company}**\n"
            f"ATS Match: **{res.match_score_before}% → {res.match_score_after}%** "
            f"(Audit: {'PASSED' if res.audit.passed else 'CHECK'}, Mode: `{res.mode_used}`)"
        )
        return msg, res.files_written

    def _tailor_from_input(self, target: str) -> tuple[str, list[str]]:
        cfg = self._reload()
        base_resume = read_resume_text(cfg.ats.base_resume_path)
        cleaned = target.strip()
        if cleaned.startswith(("http://", "https://")):
            job = client_from_config(cfg).read_linkedin_job(cleaned, backend=cfg.agent_reach.backend)
            if job is None:
                return f"Could not read LinkedIn job from `{cleaned}`.", []
        else:
            job_id = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:8]
            first_line = next((ln.strip("# ").strip() for ln in cleaned.splitlines() if ln.strip()), "Target Role")
            job = JobListing(
                job_id=job_id,
                title=first_line[:80],
                company="Custom JD",
                location="Unspecified",
                url="",
                description=cleaned,
            )
        res = tailor_resume(base_resume, job, cfg.ats, write_files=True)
        msg = (
            f"**{job.title} @ {job.company}**\n"
            f"ATS Match: **{res.match_score_before}% → {res.match_score_after}%** "
            f"(Audit: {'PASSED' if res.audit.passed else 'CHECK'}, Mode: `{res.mode_used}`)"
        )
        return msg, res.files_written

    async def handle_interaction(self, interaction: dict) -> None:
        itype = interaction.get("type")
        iid = str(interaction["id"])
        itoken = str(interaction["token"])
        app_id = str(interaction["application_id"])
        data = interaction.get("data") or {}
        cid = str(data.get("custom_id") or "")

        if itype == 3:  # Button click
            if cid == "lja:toggle_watch":
                self.watching = not self.watching
                self._ensure_watch_task()
                panel = build_control_panel_payload(
                    watching=self.watching,
                    interval_seconds=self.cfg.poll_interval_seconds,
                )
                await self._callback(iid, itoken, {"type": 7, "data": panel})
                return

            if cid == "lja:tailor_modal":
                await self._callback(iid, itoken, {
                    "type": 9,
                    "data": {
                        "custom_id": "lja:tailor_submit",
                        "title": "Tailor Resume for Job",
                        "components": [{
                            "type": 1,
                            "components": [{
                                "type": 4,
                                "custom_id": "target",
                                "label": "LinkedIn Job URL or Pasted Description",
                                "style": 2,
                                "required": True,
                                "placeholder": "https://www.linkedin.com/jobs/view/... or paste JD text",
                            }],
                        }],
                    },
                })
                return

            if cid == "lja:filters_modal":
                cfg = self._reload()
                s0 = cfg.searches[0] if cfg.searches else None
                await self._callback(iid, itoken, {
                    "type": 9,
                    "data": {
                        "custom_id": "lja:filters_submit",
                        "title": "Customize Search & Filters",
                        "components": [
                            _modal_input("query", "Job Search Query", value=s0.query if s0 else "Software Engineer Intern", required=True),
                            _modal_input("location", "Location", value=s0.location if s0 else ""),
                            _modal_input("job_types", "Job Types (comma-separated)", value=", ".join(cfg.filters.job_types), placeholder="internship, full_time, part_time, contract"),
                            _modal_input("work_modes", "Work Modes (comma-separated)", value=", ".join(cfg.filters.work_modes), placeholder="remote, hybrid, onsite"),
                            _modal_input("any_keywords", "Keywords (comma-separated)", value=", ".join(cfg.filters.any_keywords)),
                        ],
                    },
                })
                return

            # Heavy actions: defer ephemerally first (<3s requirement), then edit @original
            await self._callback(iid, itoken, {"type": 5, "data": {"flags": 64}})
            try:
                if cid == "lja:check":
                    summary, _ = await self._run_guarded_check()
                    lines = [
                        f"Checked **{summary.fetched_count}** listing(s) · "
                        f"24h matches: **{len(summary.matched_24h_jobs)}** · "
                        f"New alerts posted: **{len(summary.new_jobs)}**"
                    ]
                    if summary.first_run_suppressed:
                        lines.append("*(First-run seeding suppressed channel flood; future runs will alert.)*")
                    for msg in (*summary.warnings, *summary.errors):
                        lines.append(f"⚠️ {msg}")
                    await self._edit_original(app_id, itoken, {"content": _clamp("\n".join(lines), limit=2000)})
                    return

                if cid == "lja:jobs24h":
                    cfg = self._reload()
                    cached = await asyncio.to_thread(
                        StateStore(cfg.db_path).get_recent_24h_jobs,
                        max_age_hours=cfg.filters.max_age_hours,
                    )
                    jobs = filter_listings(cached, cfg.filters, reclassify=False)
                    if not jobs:
                        await self._edit_original(app_id, itoken, {
                            "content": "No cached matches from the last 24 hours. Click **🔍 Check Now** to fetch live."
                        })
                        return
                    lines = [f"**{len(jobs)} matching job(s) posted within 24 hours:**"]
                    for idx, j in enumerate(jobs[:15], start=1):
                        age = j.posted_age_text or "recent"
                        lines.append(f"{idx}. [{j.title} @ {j.company}]({j.url}) — {j.location} (`{age}`, {j.match_score}%)")
                    await self._edit_original(app_id, itoken, {"content": _clamp("\n".join(lines), limit=2000)})
                    return

                if cid.startswith("lja:tailor:"):
                    job_id = cid.split(":", 2)[2]
                    content, files = await asyncio.to_thread(self._tailor_for_job_id, job_id)
                    await self._edit_original(app_id, itoken, {"content": _clamp(content, limit=2000)}, files=files or None)
                    return
            except Exception as exc:
                await self._edit_original(app_id, itoken, {"content": f"Error: {exc}"})
            return

        if itype == 5:  # Modal submit
            vals = _modal_values(data)
            if cid == "lja:filters_submit":
                cfg = await asyncio.to_thread(
                    update_config_filters,
                    self.config_path,
                    query=vals.get("query"),
                    location=vals.get("location"),
                    job_types=[s.lower() for s in _split_csv(vals.get("job_types", ""))],
                    work_modes=[s.lower() for s in _split_csv(vals.get("work_modes", ""))],
                    any_keywords=_split_csv(vals.get("any_keywords", "")),
                )
                self.cfg = cfg
                s0 = cfg.searches[0]
                await self._callback(iid, itoken, {
                    "type": 4,
                    "data": {
                        "flags": 64,
                        "content": (
                            f"✅ Saved filters: **{s0.query}** (`{s0.location or 'Any location'}`)\n"
                            f"Types: `{', '.join(cfg.filters.job_types) or 'all'}` · "
                            f"Modes: `{', '.join(cfg.filters.work_modes) or 'all'}` · "
                            f"Keywords: `{', '.join(cfg.filters.any_keywords) or 'any'}`"
                        ),
                    },
                })
                return

            if cid == "lja:tailor_submit":
                await self._callback(iid, itoken, {"type": 5, "data": {"flags": 64}})
                try:
                    content, files = await asyncio.to_thread(self._tailor_from_input, vals.get("target", ""))
                    await self._edit_original(app_id, itoken, {"content": _clamp(content, limit=2000)}, files=files or None)
                except Exception as exc:
                    await self._edit_original(app_id, itoken, {"content": f"Error: {exc}"})

    async def _safe_handle_interaction(self, interaction: dict) -> None:
        try:
            await self.handle_interaction(interaction)
        except Exception as exc:
            print(f"[bot interaction error] {exc}", file=sys.stderr)

    async def run_forever(self) -> None:
        try:
            import websockets  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "`websockets` is required for `lja bot`. Install with `pip install websockets`."
            ) from exc

        if not self.channel_id:
            raise RuntimeError("Set `notifications.discord_channel_id` in config.json before starting `lja bot`.")
        if not self.bot_token:
            raise RuntimeError(f"Set `{self.cfg.notifications.discord_token_env}` in .env or your shell before starting `lja bot`.")

        gw_info = await asyncio.to_thread(
            discord_json_request,
            f"{DISCORD_API_BASE}/gateway/bot",
            method="GET",
            bot_token=self.bot_token,
        )
        gw_url = f"{gw_info['url'].rstrip('/')}/?v=10&encoding=json"
        last_seq: int | None = None

        while True:
            invalid_session = False
            try:
                async with websockets.connect(gw_url, max_size=4 * 1024 * 1024) as ws:
                    hello = json.loads(await ws.recv())
                    hb_interval = float(hello["d"]["heartbeat_interval"]) / 1000.0
                    ack_received = True
                    await ws.send(json.dumps({
                        "op": 2,
                        "d": {
                            "token": self.bot_token,
                            "intents": 1,
                            "properties": {"os": sys.platform, "browser": "lja", "device": "lja"},
                        },
                    }))

                    async def _heartbeat() -> None:
                        nonlocal ack_received
                        while True:
                            await asyncio.sleep(hb_interval)
                            if not ack_received:
                                await ws.close()
                                return
                            ack_received = False
                            await ws.send(json.dumps({"op": 1, "d": last_seq}))

                    hb_task = asyncio.create_task(_heartbeat())
                    try:
                        async for raw in ws:
                            event = json.loads(raw)
                            if event.get("s") is not None:
                                last_seq = event["s"]
                            op = event.get("op")
                            if op == 1:
                                await ws.send(json.dumps({"op": 1, "d": last_seq}))
                            elif op == 11:
                                ack_received = True
                            elif op == 7:
                                break
                            elif op == 9:
                                invalid_session = True
                                break
                            elif op == 0:
                                ev_type = event.get("t")
                                if ev_type == "READY":
                                    print(f"Discord bot online in channel {self.channel_id}.")
                                    if not self._panel_posted:
                                        msg = await self._post_channel(
                                            build_control_panel_payload(
                                                watching=self.watching,
                                                interval_seconds=self.cfg.poll_interval_seconds,
                                            )
                                        )
                                        self._panel_message_id = str(msg.get("id") or "") or None
                                        self._panel_posted = True
                                    self._ensure_watch_task()
                                elif ev_type == "INTERACTION_CREATE":
                                    asyncio.create_task(self._safe_handle_interaction(event["d"]))
                    finally:
                        hb_task.cancel()
                        await asyncio.gather(hb_task, return_exceptions=True)
                if invalid_session:
                    await asyncio.sleep(2)
            except asyncio.CancelledError:
                raise
            except DiscordDeliveryError as exc:
                if exc.permanent:
                    raise
                print(f"[bot warn] {exc}; reconnecting in 5s...", file=sys.stderr)
                await asyncio.sleep(5)
            except Exception as exc:
                print(f"[bot warn] Gateway disconnected ({exc}); reconnecting in 5s...", file=sys.stderr)
                await asyncio.sleep(5)


def run_discord_bot(config_path: str | Path, *, start_watching: bool = False) -> int:
    """Entrypoint to run the interactive Discord bot until Ctrl+C."""
    runner = DiscordBotRunner(config_path, start_watching=start_watching)
    try:
        asyncio.run(runner.run_forever())
    except KeyboardInterrupt:
        print("\nDiscord bot stopped.")
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0
