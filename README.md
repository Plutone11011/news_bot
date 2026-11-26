# news-bot

Personal Telegram hub for AI news, running on Cloudflare Python Workers (daily cron + KV).

**Sources**
- `artificial_analysis`: top-5 digest every `AA_EVERY_DAYS` days (default 5) of the [Artificial Analysis](https://artificialanalysis.ai) leaderboards (LLM Intelligence Index plus domain leaders, image, video, speech, music) with rank arrows against the previous digest. It uses the free Data API, about 15 of the 100 daily requests. Pro-only boards (Decision Index, Coding Agents, Open weights by size) switch on automatically when the key's tier is Pro.

## Layout
```
src/news_bot/
  core/source.py        Source contract: run(ctx, prev_state) -> SourceResult(posts, new_state)
  core/pipeline.py      run → send → commit state (only after every post is delivered)
  sources/registry.py   wires ENABLED_SOURCES → Source instances
  sources/artificial_analysis/  client, boards, digest (pure), render (pure)
  bot/                  Telegram client + HTML helpers
  stores/kv_store.py    Workers KV / local JSON / in-memory
  entry/                cf_worker.py (on_fetch, on_scheduled), cli.py
```
To add a source, implement `Source` and register it in `sources/registry.py`. Feed-style sources set `Post.dedup_key`, and the pipeline skips anything already sent.

## Local usage
Put `ARTIFICIAL_ANALYSIS_KEY`, `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in `.env` (see `.dev.vars.example`).
```
uv sync --extra dev
uv run pytest
uv run news-bot aa-probe            # raw JSON of every endpoint → data/aa_raw/
uv run news-bot run --dry-run       # print the digest, no sends / writes
uv run news-bot send-test
uv run news-bot run [--force]       # deliver; state in data/kv.json
```

## Deploy
```
wrangler kv namespace create NEWS_BOT_KV         # paste IDs into wrangler.toml
wrangler secret put TELEGRAM_BOT_TOKEN           # + TELEGRAM_CHAT_ID, RUN_SECRET, ARTIFICIAL_ANALYSIS_KEY
wrangler deploy
curl "https://<worker>/check?secret=…&force=1"   # manual run; /health shows last run
```
Data from Artificial Analysis requires attribution, which every message includes.
