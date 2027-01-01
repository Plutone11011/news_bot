# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Personal Telegram bot for AI news, deployed as a **Cloudflare Python Worker** (Pyodide) with a cron trigger and Workers KV. The same code also runs locally on CPython through the `news-bot` CLI. Sources: `artificial_analysis` (leaderboard digest every N days), `newsletter_dds` (Daily Dose of DS emails from Gmail, summarized per section by OpenRouter free models) and `newsletter_tldr` (yesterday's TLDR and TLDR AI emails, same pipeline, at night). See README.md for the user-facing details and the Gmail OAuth setup.

## Commands

```
uv sync --extra dev                                   # dev deps (pytest, pytest-asyncio, aiohttp)
uv run pytest                                         # all tests (asyncio_mode=auto)
uv run pytest tests/test_dds_split.py -k kit          # single test
uv run news-bot run --dry-run [--source <id>]         # print posts, no sends / store writes
uv run news-bot newsletter --file <x.html> --no-llm   # newsletter splitter only, offline
uv run news-bot newsletter --id <gmail id> --dry-run  # full newsletter pipeline, printed
                                                      # add --source newsletter_tldr for TLDR
npx.cmd wrangler dev                                  # run the worker locally in workerd (real Pyodide)
npx.cmd wrangler deploy
npx.cmd wrangler tail --format json                   # live production logs (cron ticks + requests)
npx.cmd wrangler kv key get "<key>" --binding NEWS_BOT_KV --remote
```
Wrangler isn't installed globally. Call it through `npx.cmd` on this Windows machine; plain `npx` can be blocked by the PowerShell execution policy. The CLI reads secrets from `.env` (template: `.dev.vars.example`). Local state lives in `data/kv.json`, which is gitignored like the rest of `data/`.

There is no linter or formatter configured.

## Architecture

**Source contract** (`core/source.py`): `Source.run(ctx, prev_state) -> SourceResult(posts, new_state)`. Sources never send to Telegram or persist their own state.

**Pipeline** (`core/pipeline.py`):
- `run_sources` isolates errors per source.
- `send_posts` delivers posts and skips any `Post.dedup_key` already marked seen in KV.
- `new_state` is committed **only if every post was delivered**, so a failed send retries next run from the same baseline.
- `Source.start_hour` is the earliest local hour a source runs; `force` and dry runs ignore it. The cron also ticks at night for `newsletter_tldr`, so daytime sources must set it.
- `min_interval_days` spaces out digest sources and only counts successful deliveries.

**Wiring:** `sources/registry.py` maps `ENABLED_SOURCES` to instances and fails fast on missing secrets. A missing secret for one source breaks the whole run, including the other sources. `config.py` reads env values from either `os.environ`/dict or the Workers JS `env` proxy.

**Runtime-agnostic I/O:** all network access goes through `toolkits/http_client.HttpClient`, which uses aiohttp locally and `js.fetch` on Workers. `stores/kv_store.KVStore` has three backends: Workers KV, a local JSON file and in-memory. Gmail (`toolkits/gmail.py`, OAuth refresh token) and OpenRouter (`toolkits/openrouter.py`) are built on `HttpClient`. Keep new integrations on these abstractions, so they work in both runtimes and are testable with `FakeHttp`.

**Newsletters are KV-backed state machines** (`sources/newsletter/base.py`, subclassed in `dds.py` and `tldr.py`, listed in `NEWSLETTERS`), designed around the Workers CPU limit:
- Each email is a job stored under `src:<source id>:job:<gmail id>`. The source state `{"active": [...], "done": [...]}` lives under `src:<source id>:state`.
- Every cron tick advances each active job by **one** phase: `fetch → split → summarize → ready`. At most one job is split per tick, since a split uses most of the CPU budget. Delivery happens once the local hour (Europe/Rome) is at least `DDS_SEND_HOUR` / `TLDR_SEND_HOUR`.
- `newsletter_tldr` starts at `TLDR_SEND_HOUR`, lists only the emails received the previous local day, and stores that `day` in its state, so later ticks make no Gmail call. Its sections are a fixed rubric (`fixed_sections`): titles are kept and a `SKIP` reply counts as a failure.
- Network waits don't count as CPU, so all sections are summarized concurrently. A failed section stays `pending` and is retried on later ticks, up to `MAX_SECTION_ATTEMPTS`.
- Job docs are written during `run()`, but the active/done lists commit only through the pipeline's delivery rule.
- `step()` serves the `/newsletter?secret&id=[&source=]` endpoint: one phase per HTTP call, no time gate, and the job ends up `delivered`. The CLI `newsletter` command runs every phase in one go.

**Splitting** (`sources/newsletter/split.py`): pure regex and string operations, with no `html.parser`, because of CPU cost.
- The newsletter is built with Kit (ConvertKit). A section starts where an `<h3>` kicker is directly followed by an `<h2>` title. Those are tagged with the private-use char `` before the HTML is flattened.
- An uppercase-line heuristic is the fallback for other layouts.
- Promo sections are dropped by the `PROMO_MARKERS` denylist on kicker and title, and the LLM may also reply `SKIP`.
- TLDR has its own splitter (`tldr_split.py`): `<h1>` opens a section, each `<table eo-block="text">` is one story. "(Sponsor)" and TLDR hiring stories are cut, and the text stops at the "Want to advertise / work at TLDR?" footer.
- Raw DDS dumps from `newsletter --dump` go to `data/newsletter_raw/`. `test_real_dumps_split_sanely` runs over them when present. TLDR dumps go to `data/tldr_raw/`, with their own test. They are deliberately not committed, because they contain personal tracking and unsubscribe links. Committed fixtures are synthetic.

**Schedule:** `wrangler.toml` cron `*/10 0-2,6-8 * * *` (UTC). The night window serves `newsletter_tldr` (02:00 Rome is 00:00 UTC in summer, 01:00 in winter); the morning one serves the others. Artificial Analysis delivers on the first due tick, and its later ticks cost one KV read. The morning window has to reach 08:xx UTC, because that's when 09:00 Rome falls in winter.

## Pyodide / Workers pitfalls (each of these has broken production)

- **Never pass a Python coroutine to `ctx.waitUntil`.** JS receives a borrowed proxy that is destroyed when the call returns, so the work silently never runs. `await` directly in `on_scheduled` and `on_fetch`.
- **Never pass Python dicts to JS APIs** (`Response.new(..., headers={...})`, fetch init, KV options). They become a JS `Map` and crash the isolate with error 1101. Convert with `to_js(d, dict_converter=Object.fromEntries)`. In `entry/cf_worker.py`, build every reply through `_respond()`.
- `pyproject.toml` has `dependencies = []`: runtime code must be stdlib only. aiohttp is dev-only, for the CLI.
- `zoneinfo` may be missing on Pyodide. `core/source.local_now` falls back to a hand-computed CET/CEST offset.
- Unit tests don't exercise Pyodide. Check changes to `entry/cf_worker.py` or JS interop with `wrangler dev` before deploying.

## Tests

`tests/conftest.py` provides `FakeHttp`: it serves Artificial Analysis fixtures by URL and records Telegram posts in `.telegram`, with a `telegram_fail` toggle. `tests/test_dds_source.py` subclasses it to fake Google OAuth, Gmail and OpenRouter, and drives the newsletter state machine tick by tick with `run_sources(..., now=...)`.
