# Mastery Curve crawler

Collects Ranked Solo/Duo games **while they are being played**, so every participant's champion mastery is the
exact pre-game value (0 = genuine first game). Results are attached from match-v5 after the game ends.
Writes `data/crawl.sqlite` (schema in `SPEC.md` §2; analysis reads the `samples` view).

## Setup
Put your key in the project root `.env` (never commit it):
```
RIOT_API_KEY=RGAPI-xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
```
(or set the `RIOT_API_KEY` environment variable). Python deps: `.venv` with `aiohttp`.

## Commands
```
.venv/Scripts/python crawler/crawl.py check                 # key valid? which platforms work? learned limits
.venv/Scripts/python crawler/crawl.py run                   # crawl all platforms until stopped
.venv/Scripts/python crawler/crawl.py run --platforms EUW1,NA1,KR --hours 6
.venv/Scripts/python crawler/crawl.py stats                 # totals, stale rate, per-platform, request mix
```
`run` options: `--hours H` / `--max-games N` (then drain live games for `--drain-minutes`, default 35),
`--db PATH`, `--log PATH`, `--report-every SECONDS`, `--no-featured`, `--no-tier-balance` (more games/hour,
but the elo mix drifts toward whatever the first seeds were), `--stale-margin-min M`.

Stopping: `Ctrl+C` (immediate, state saved) · create `data/STOP` (stop discovering, drain live games, exit) ·
create `data/STOP_NOW` (immediate). Re-running `run` resumes: pending live games get their results, candidates
persist. An expired key stops the crawl cleanly with exit code 3 — drop a fresh key in `.env` and rerun.

## How it schedules (per routing value; dev key ≈ 0.77 req/s after the 92% safety margin)
Platform route, highest priority first: mastery lookups for live games → featured-games poll (10 min; 403 for dev
keys → auto-disabled; off with `--no-featured`) → ladder pages (league-v4, when the discovery queue runs low, plus
one page every 5 min for the most under-sampled tier) → spectator probes.

Region route, highest priority first: match-v5 result checks (due-time order; first at start + 26 min, retry every
5 min stretching with backlog, give up at start + 110 min) → **active-session discovery**, only with spare budget
(6 slots of the 120 s window + every check due within 60 s are kept free for results) and only for platforms that
have < 120 probe-ready post-game candidates and a small mastery backlog:
  1. ladder seed (weighted by wins+losses, `inactive` skipped) → `match-ids?queue=420&startTime=now-75min&count=1`;
     empty → dropped (not in a session; costs no platform budget),
  2. new match id → match detail; ended ≤ 25 min ago ("fresh") → its 10 players become post-game candidates with the
     same schedule as players of our own finished games (tier inherited from the seed); 25–45 min → added too (they
     land in the late, low-yield delay buckets); older → dropped. Every match id is remembered (`seen_matches`).

Cold ladder seeds are probed directly only as exploration (5% of ladder entries, ≤ 3% of probes) or when a platform
has nothing better to probe. Probe candidates are bucketed by (minutes since their previous game ended, misses, tier);
the bucket with the best observed yield (new ranked game per probe) × tier weight is probed first. The 60 s line
shows yield by candidate source (post = our finished games, disc = discovery, seed = cold ladder) and discovery
counters. `--no-discovery` turns discovery off (A/B).

Elo balance: snowball lineages stay near their seed's MMR, so candidate choice and seeding are weighted by
sqrt(target share / observed share) per tier (clipped 0.5–2) toward the ranked population mix (Iron 7%, Bronze 17%,
Silver 19%, Gold 19%, Plat 16%, Emerald 13%, Diamond 7%, Master+ 2%). Each game stores the lineage's `tier_hint`.
Featured games carry no tier, so they are stored with `source='featured'` and never start a lineage.

Rate limits: counted conservatively (a request occupies the window from dispatch until its response arrives, so
latency spikes can't squeeze extra requests into a server-side window), 92% of the advertised limit, adapting to
`X-App-Rate-Limit` / `X-Method-Rate-Limit` headers — a production key speeds up automatically.

Exactness guards: a mastery row is `stale` (excluded) if `lastPlayTime >= game start`, if it was fetched more than
50 min after the game started, or if it was fetched after the match's `gameEndTimestamp`.

## Testing without a key
```
.venv/Scripts/python crawler/mock_riot.py --port 8089 --scale 20 --platforms EUW1,NA1,KR
RIOT_API_KEY=RGAPI-mock .venv/Scripts/python crawler/crawl.py run --platforms EUW1,NA1,KR \
    --base-url http://127.0.0.1:8089 --db data/mocktest.sqlite --log data/mocktest.log --hours 2 --report-every 15
```
The mock simulates players who chain games, rate-limit headers, 429s and 500s; the crawler syncs its clock to the
mock (`/__clock`), so `--hours 2` at scale 20 takes 6 real minutes.
