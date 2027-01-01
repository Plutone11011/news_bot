# news-bot

Personal Telegram hub for AI news, running on Cloudflare Python Workers (cron + KV).

**Sources**
- `artificial_analysis`: top-5 digest every `AA_EVERY_DAYS` days (default 5) of the [Artificial Analysis](https://artificialanalysis.ai) leaderboards (LLM Intelligence Index plus domain leaders, image, video, speech, music) with rank arrows against the previous digest. It uses the free Data API, about 15 of the 100 daily requests. Pro-only boards (Decision Index, Coding Agents, Open weights by size) switch on automatically when the key's tier is Pro.
- `newsletter_dds`: every [Daily Dose of DS](https://www.dailydoseofds.com) email (`avi@dailydoseofds.com`) is read from Gmail, split into its topic boxes (between TODAY'S ISSUE and THAT'S A WRAP, with sales and marketing boxes dropped), and each box is summarized by an OpenRouter free model (`openrouter/free`). You get one Telegram message per topic at 09:00 Europe/Rome.
- `newsletter_tldr`: every night from 02:00 Europe/Rome, the previous day's [TLDR](https://tldr.tech) and TLDR AI emails (`dan@tldrnewsletter.com`) go through the same pipeline. You get one message per section (Headlines & Launches, Quick Links…) with one bullet per story. Sponsored stories, TLDR's own hiring ads and the "Want to advertise in / work at TLDR?" blocks are dropped. TLDR arrives around 02:20 and TLDR AI around 02:30, because each phase takes one 10-minute tick and only one email is split per tick.

## Layout
```
src/news_bot/
  core/source.py        Source contract: run(ctx, prev_state) -> SourceResult(posts, new_state)
  core/pipeline.py      run → send → commit state (only after every post is delivered)
  sources/registry.py   wires ENABLED_SOURCES → Source instances
  sources/artificial_analysis/  client, boards, digest (pure), render (pure)
  sources/newsletter/   base (job state machine), dds, tldr; splitters, prompt, render (pure)
  toolkits/             http_client, gmail (OAuth refresh token), openrouter
  bot/                  Telegram client + HTML helpers
  stores/kv_store.py    Workers KV / local JSON / in-memory
  entry/                cf_worker.py (on_fetch, on_scheduled), cli.py
```
To add a source, implement `Source` and register it in `sources/registry.py`. Feed-style sources set `Post.dedup_key`, and the pipeline skips anything already sent.

## How the newsletter fits Workers' 10ms CPU limit
Waiting on the network isn't CPU time, but parsing is. Each email therefore becomes a job in KV, and each cron tick (every 10 min, 00:00–02:50 UTC for TLDR and 06:00–08:50 UTC for the rest) moves it forward one phase: `fetch` (Gmail) → `split` (regex only) → `summarize` (all sections in parallel; a section that fails is retried on the next tick, up to 3 times) → `ready`. A Daily Dose job is delivered once it is 09:00 in Rome, which is the 07:00 UTC tick in summer and the 08:00 UTC tick in winter.

## Gmail setup (once)
1. In Google Cloud, create a project, enable the **Gmail API**, and configure the OAuth consent screen (External, add yourself as a user). Then **publish it to "In production"**. Unverified is fine for your own account, but in "Testing" mode refresh tokens expire after 7 days.
2. Create an OAuth client of type **Desktop app** and put `GMAIL_CLIENT_ID` and `GMAIL_CLIENT_SECRET` in `.env`.
3. Run `uv run news-bot gmail-auth`, approve read-only access, and copy the printed `GMAIL_REFRESH_TOKEN` into `.env`.

## Local usage
Put `ARTIFICIAL_ANALYSIS_KEY`, `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in `.env` (see `.dev.vars.example`).
```
uv sync --extra dev
uv run pytest
uv run news-bot aa-probe            # raw JSON of every endpoint → data/aa_raw/
uv run news-bot run --dry-run       # print the digest, no sends / writes
uv run news-bot send-test
uv run news-bot run [--force]       # deliver; state in data/kv.json

# Newsletter: test specific emails (all phases at once, no 9:00 gate)
uv run news-bot newsletter --list                     # recent ids + subjects
uv run news-bot newsletter --id <id> --dump           # raw HTML → data/newsletter_raw/
uv run news-bot newsletter --file <x.html> --no-llm   # just the split, offline and free
uv run news-bot newsletter --latest --dry-run         # print the summaries
uv run news-bot newsletter --id <id>                  # send (re-runs skip already-sent posts)
# Add --source newsletter_tldr to any of these for TLDR / TLDR AI
```

## Deploy
```
wrangler kv namespace create NEWS_BOT_KV         # paste IDs into wrangler.toml
wrangler secret put TELEGRAM_BOT_TOKEN           # + TELEGRAM_CHAT_ID, RUN_SECRET, ARTIFICIAL_ANALYSIS_KEY,
                                                 #   OPENROUTER_API_KEY, GMAIL_CLIENT_ID, GMAIL_CLIENT_SECRET, GMAIL_REFRESH_TOKEN
wrangler deploy
curl "https://<worker>/check?secret=…&force=1"   # manual run; /health shows last run
curl "https://<worker>/newsletter?secret=…&id=<gmail id>"  # one phase per call; repeat until "phase": "delivered"
                                                 # (&source=newsletter_tldr for TLDR)
```
Data from Artificial Analysis requires attribution, which every message includes.
