# Mastery Curve

**How much does experience on a champion change your win rate?** Win rate vs. champion mastery for every League of
Legends champion, from our own Ranked Solo/Duo dataset — with *exact pre-game* mastery.

## How the data is collected
Most mastery analyses look up a player's mastery *after* the games, which already includes the points from those
games (winners earn more, and people who win on a new champion keep playing it). That pushes winners out of the
low-mastery buckets and makes first-time win rates look worse than they are.

This project samples games **while they are being played** (Riot `spectator-v5`), looks up every participant's
mastery on the champion they are playing *during* the game (`champion-mastery-v4`; "never played" = a genuine first
game), and attaches the result from `match-v5` afterwards. A guard rejects any lookup whose `lastPlayTime` shows the
game was already counted. Players are followed into their next games (snowball sampling, balanced toward the ranked
tier distribution), on all 15 servers.

## Pieces
| folder | what |
|---|---|
| `crawler/` | async Riot API crawler (rate-limit aware, resumable) → `data/crawl.sqlite` |
| `analysis/` | penalised spline logistic model, partially pooled toward the all-champion curve → `web/public/data/mastery.json` |
| `web/` | Vite + React static site (overview tier list, quadrant chart, per-champion curves, search) |
| `deploy/` | Docker runtime for the home server: crawler + hourly publisher |
| `SPEC.md` | data contracts between the pieces |

## Running
```bash
# home server (Docker): crawl forever + publish hourly
docker compose up -d --build                 # crawler
docker compose --profile publish up -d       # publisher (needs data/secrets/deploy_key)
deploy/set-key.sh RGAPI-...                  # new Riot key (dev keys expire every 24 h)
tail -f data/crawl.log                       # progress

# local development
python -m venv .venv && .venv/Scripts/pip install aiohttp numpy scipy pandas
.venv/Scripts/python analysis/synth_db.py && .venv/Scripts/python analysis/build_dataset.py --db data/synth.sqlite
npm --prefix web install && npm --prefix web run dev
```

Raw crawl data contains player ids and never leaves the server; only aggregated statistics are published.

*Mastery Curve isn't endorsed by Riot Games and doesn't reflect the views or opinions of Riot Games or anyone
officially involved in producing or managing Riot Games properties. Riot Games and all associated properties are
trademarks or registered trademarks of Riot Games, Inc.*
