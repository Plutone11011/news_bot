"""Email newsletter → one summarized Telegram post per section.

Workers give ~10ms of CPU per invocation, so each email is a *job* kept in KV
and advanced by one phase per cron tick::

    fetch → split → summarize → ready → (delivered at ``send_hour`` local time)

Waiting on Gmail / OpenRouter isn't CPU time, so all pending sections of a job
are summarized concurrently in a single tick. A section whose LLM call fails
stays pending and is retried on the next tick, up to ``MAX_SECTION_ATTEMPTS``.
"""
from __future__ import annotations

import asyncio
import logging
from abc import abstractmethod
from typing import TYPE_CHECKING, Any

from news_bot.core.pipeline import send_posts, state_key
from news_bot.core.source import Post, Source, SourceContext, SourceResult
from news_bot.sources.newsletter.prompt import build_messages, parse_summary
from news_bot.sources.newsletter.render import render_failed, render_section
from news_bot.sources.newsletter.split import Section
from news_bot.toolkits.gmail import GmailClient
from news_bot.toolkits.openrouter import DEFAULT_MODEL, OpenRouterClient

if TYPE_CHECKING:
    from typing import Self

    from news_bot.bot.telegram import TelegramClient
    from news_bot.config import Config
    from news_bot.stores.kv_store import KVStore
    from news_bot.toolkits.http_client import HttpClient

log = logging.getLogger(__name__)

JOB_TTL_S = 14 * 24 * 3600
DONE_KEEP = 60
MAX_SECTION_ATTEMPTS = 3
MAX_JOB_ERRORS = 6  # consecutive fetch/split failures before a job is dropped


def new_job(msg_id: str, *, deliver_now: bool = False, html: str | None = None,
            subject: str = "") -> dict[str, Any]:
    """A job starts at ``fetch``; passing ``html`` (local file) starts it at ``split``."""
    job: dict[str, Any] = {"id": msg_id, "phase": "fetch", "deliver_now": deliver_now,
                           "subject": subject, "from_name": "", "date": "", "url": None,
                           "sections": [], "skipped": [], "errors": 0}
    if html is not None:
        job.update(html=html, phase="split")
    return job


class NewsletterSource(Source):
    """Shared state machine. Subclasses pick the emails (:meth:`discover`), the
    splitter (:meth:`split`) and the prompt."""

    source_id = "newsletter"  # abstract placeholder, always overridden
    default_name: str  # shown in the post footer
    system_prompt: str
    # Sections are a fixed rubric: keep their own title, and treat a SKIP reply as
    # a failed attempt instead of silently dropping the section.
    fixed_sections: bool = False

    def __init__(self, *, sender: str, send_hour: int,
                 gmail_client_id: str | None = None,
                 gmail_client_secret: str | None = None,
                 gmail_refresh_token: str | None = None,
                 openrouter_api_key: str | None = None,
                 openrouter_model: str = DEFAULT_MODEL) -> None:
        self._gmail_creds = (gmail_client_id, gmail_client_secret, gmail_refresh_token)
        self._openrouter = (openrouter_api_key, openrouter_model)
        self.sender = sender
        self.send_hour = send_hour

    @classmethod
    def _from_config(cls, cfg: "Config", *, sender: str, send_hour: int) -> "Self":
        return cls(sender=sender, send_hour=send_hour,
                   gmail_client_id=cfg.gmail_client_id,
                   gmail_client_secret=cfg.gmail_client_secret,
                   gmail_refresh_token=cfg.gmail_refresh_token,
                   openrouter_api_key=cfg.openrouter_api_key,
                   openrouter_model=cfg.openrouter_model)

    @classmethod
    @abstractmethod
    def from_config(cls, cfg: "Config") -> "Self":
        raise NotImplementedError

    @abstractmethod
    async def discover(self, ctx: SourceContext, prev_state: dict[str, Any] | None) -> list[str]:
        """Gmail ids to process, newest first. Already known ids are filtered by :meth:`run`."""
        raise NotImplementedError

    @abstractmethod
    def split(self, html: str) -> tuple[list[Section], list[tuple[Section, str]]]:
        """``(kept, [(skipped, reason)])``; regex / string ops only (CPU budget)."""
        raise NotImplementedError

    def name_of(self, job: dict[str, Any]) -> str:
        return self.default_name

    def job_key(self, msg_id: str) -> str:
        return f"src:{self.source_id}:job:{msg_id}"

    # Clients are built lazily so offline paths (``--file --no-llm``) need no secrets.
    def gmail(self, http: "HttpClient") -> GmailClient:
        cid, secret, token = self._gmail_creds
        if not (cid and secret and token):
            raise RuntimeError("GMAIL_CLIENT_ID / GMAIL_CLIENT_SECRET / GMAIL_REFRESH_TOKEN missing")
        return GmailClient(http, cid, secret, token)

    def llm(self, http: "HttpClient") -> OpenRouterClient:
        key, model = self._openrouter
        if not key:
            raise RuntimeError("OPENROUTER_API_KEY missing")
        return OpenRouterClient(http, key, model)

    # ------------------------------------------------------------------
    # Cron entry
    # ------------------------------------------------------------------
    async def run(self, ctx: SourceContext, prev_state: dict[str, Any] | None) -> SourceResult:
        active: list[str] = list((prev_state or {}).get("active") or [])
        done: list[str] = list((prev_state or {}).get("done") or [])

        ids = await self.discover(ctx, prev_state)
        fresh = [i for i in ids if i not in active and i not in done]
        for msg_id in reversed(fresh):  # oldest first → chronological delivery
            await self.save_job(ctx.store, new_job(msg_id))
            active.append(msg_id)

        posts: list[Post] = []
        split_done = False  # splitting one email takes most of the CPU budget of a tick
        for msg_id in list(active):
            job = await self.load_job(ctx.store, msg_id)
            if job is None or job["phase"] == "delivered":  # expired, or sent via /newsletter
                active.remove(msg_id)
                if job is not None:
                    done.append(msg_id)
                continue
            if job["phase"] == "split":
                if split_done:
                    continue
                split_done = True
            if job["phase"] != "ready":
                try:
                    await self.advance(ctx, job)
                    job["errors"] = 0
                except Exception as exc:  # noqa: BLE001 — one job must not sink the others
                    job["errors"] = job.get("errors", 0) + 1
                    log.exception("newsletter job %s failed in phase %s (%d/%d)",
                                  msg_id, job["phase"], job["errors"], MAX_JOB_ERRORS)
                    if job["errors"] >= MAX_JOB_ERRORS:
                        log.error("newsletter job %s dropped: %r", msg_id, exc)
                        active.remove(msg_id)
                        done.append(msg_id)
                await self.save_job(ctx.store, job)
            if job["phase"] == "ready" and (job.get("deliver_now") or ctx.now.hour >= self.send_hour):
                posts += self.posts_for(job)
                active.remove(msg_id)
                done.append(msg_id)

        # Committed by the pipeline only once every post is delivered; on a failed
        # send the job stays active and dedup keys skip what already went out.
        return SourceResult(posts=posts, new_state={"active": active, "done": done[-DONE_KEEP:]})

    # ------------------------------------------------------------------
    # Job phases (each one cheap enough for a single invocation)
    # ------------------------------------------------------------------
    async def advance(self, ctx: SourceContext, job: dict[str, Any]) -> None:
        phase = job["phase"]
        if phase == "fetch":
            msg = await self.gmail(ctx.http).get_message(job["id"])
            job.update(subject=msg.subject, from_name=msg.from_name, date=msg.date, url=msg.url, html=msg.html,
                       phase="split")
        elif phase == "split":
            kept, skipped = self.split(job.pop("html", "") or "")
            job["sections"] = [{"kicker": s.kicker, "title": s.title, "text": s.text,
                                "status": "pending", "attempts": 0} for s in kept]
            job["skipped"] = [{"kicker": s.kicker, "title": s.title, "reason": r}
                              for s, r in skipped]
            job["phase"] = "summarize" if kept else "ready"
            log.info("newsletter %s: %d sections, %d skipped", job["id"], len(kept), len(skipped))
        elif phase == "summarize":
            llm = self.llm(ctx.http)
            pending = [s for s in job["sections"] if s["status"] == "pending"]
            await asyncio.gather(*(self._summarize(llm, s) for s in pending))
            if not any(s["status"] == "pending" for s in job["sections"]):
                job["phase"] = "ready"

    async def step(self, ctx: SourceContext, msg_id: str,
                   telegram: "TelegramClient") -> dict[str, Any]:
        """Manual run of one email (``/newsletter`` endpoint): advance one phase per
        call, deliver as soon as it's ready (no time gate). Returns a status dict."""
        job = await self.load_job(ctx.store, msg_id) or new_job(msg_id, deliver_now=True)
        status: dict[str, Any] = {"id": msg_id, "sent": 0}
        if job["phase"] not in ("ready", "delivered"):
            await self.advance(ctx, job)
        if job["phase"] == "ready":
            sent, error = await send_posts(ctx.cfg, self.source_id, self.posts_for(job),
                                           ctx.store, telegram)
            status["sent"] = sent
            if error:
                status["error"] = f"telegram: {error}"
            else:
                job["phase"] = "delivered"
                await self._mark_done(ctx.store, msg_id)
        await self.save_job(ctx.store, job)
        sections = job["sections"]
        status.update(
            phase=job["phase"], subject=job.get("subject", ""),
            **{k: sum(s["status"] == k for s in sections)
               for k in ("pending", "done", "failed", "skipped")},
            dropped=[f"{s['title']} ({s['reason']})" for s in job["skipped"]],
        )
        return status

    async def _mark_done(self, store: "KVStore", msg_id: str) -> None:
        """Keep the cron from picking this email up again."""
        state = await store.get_json(state_key(self.source_id))
        state = state if isinstance(state, dict) else {"active": [], "done": []}
        state["active"] = [i for i in state.get("active") or [] if i != msg_id]
        state["done"] = ([i for i in state.get("done") or [] if i != msg_id] + [msg_id])[-DONE_KEEP:]
        await store.put_json(state_key(self.source_id), state)

    def posts_for(self, job: dict[str, Any]) -> list[Post]:
        posts: list[Post] = []
        common = {"date": job.get("date", ""), "url": job.get("url"),
                  "name": self.name_of(job)}
        for i, s in enumerate(job["sections"]):
            if s["status"] == "done":
                html = render_section(s["summary"]["title"], s["summary"]["bullets"],
                                      kicker=s["kicker"], **common)
            elif s["status"] == "failed":
                html = render_failed(s["title"], kicker=s["kicker"], **common)
            else:  # skipped by the model
                continue
            posts.append(Post(html=html, dedup_key=f"{job['id']}:{i}"))
        return posts

    # ------------------------------------------------------------------
    async def load_job(self, store: "KVStore", msg_id: str) -> dict[str, Any] | None:
        job = await store.get_json(self.job_key(msg_id))
        return job if isinstance(job, dict) else None

    async def save_job(self, store: "KVStore", job: dict[str, Any]) -> None:
        await store.put_json(self.job_key(job["id"]), job, JOB_TTL_S)

    async def _summarize(self, llm: OpenRouterClient, section: dict[str, Any]) -> None:
        section["attempts"] = section.get("attempts", 0) + 1
        try:
            raw = await llm.complete(build_messages(self.system_prompt, section["kicker"],
                                                    section["title"], section["text"]))
            summary = parse_summary(raw, fallback_title=section["title"])
            if summary is None and self.fixed_sections:
                raise ValueError("unexpected SKIP reply")
        except Exception as exc:  # noqa: BLE001
            log.warning("summary of %r failed (attempt %d/%d): %s", section["title"],
                        section["attempts"], MAX_SECTION_ATTEMPTS, exc)
            if section["attempts"] >= MAX_SECTION_ATTEMPTS:
                section["status"] = "failed"
            return
        if summary is None:
            section["status"] = "skipped"
        else:
            section["status"] = "done"
            title = section["title"] if self.fixed_sections else summary.title
            section["summary"] = {"title": title, "bullets": summary.bullets}
