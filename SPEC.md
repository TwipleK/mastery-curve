# Mastery Curve — project spec (shared contract for all workstreams)

Goal: a clean static website that shows, for every League of Legends champion, how **win rate depends on champion
mastery points**, plus overview pages (who is easy to pick up, who needs mastery, best one-tricks, etc.).
Data is our **own dataset**, collected from the Riot API (Ranked Solo/Duo, queue 420, current season).

```
/SPEC.md            this file (source of truth for interfaces)
/.venv/             python venv (aiohttp numpy scipy pandas) -> use .venv/Scripts/python
/crawler/           async Riot API crawler -> writes /data/crawl.sqlite
/analysis/          stats pipeline: sqlite -> /web/public/data/mastery.json
/web/               Vite + React + TS static site (reads /data/mastery.json at runtime)
/data/              crawl.sqlite (WAL mode; crawler writes while analysis reads)
```

---------------------------------------------------------------------------------------------------------------------

## 1. Why the crawler uses the live-game (spectator) API — "exact pre-game mastery"

The naive approach (fetch finished matches, then look up each player's *current* mastery) is biased:
current mastery includes the points from that very game (winners earn more) and from games played afterwards
(people who win on a new champ keep playing it). That systematically pushes *winners* out of the low-mastery bins and
makes "first time" win rates look worse than they are.

So we sample games **while they are being played**:

1. find a player who is currently in a Ranked Solo/Duo game (`spectator-v5`),
2. immediately look up all 10 participants' mastery on the champion they are playing (`champion-mastery-v4
   by-champion`) — the game is not over, so this is the **mastery before the game**. A 404 means the player has never
   played that champion -> **mastery = 0 = genuine first game**.
3. Sanity check: the mastery response has `lastPlayTime` (ms). If `lastPlayTime >= gameStartTime` the snapshot already
   includes this game -> mark `stale` and exclude.
4. after the game ends, fetch the result from `match-v5` (`{PLATFORM}_{gameId}`) -> win/loss, position, patch, duration.
5. the 10 participants become probe candidates again a few minutes after the game ends (players chain games),
   so the crawler snowballs from a few seeds into a steady stream of live games.

## 2. SQLite schema (`/data/crawl.sqlite`, created by the crawler; analysis treats it as read-only)

```sql
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS games (
  platform        TEXT    NOT NULL,          -- 'EUW1','NA1','KR',...
  game_id         INTEGER NOT NULL,          -- spectator gameId
  match_id        TEXT    NOT NULL,          -- f'{platform}_{game_id}' (match-v5 id)
  region          TEXT    NOT NULL,          -- 'europe','americas','asia','sea'
  queue_id        INTEGER NOT NULL,          -- 420
  game_start      INTEGER,                   -- ms epoch (spectator gameStartTime; 0/NULL if still loading)
  discovered_at   INTEGER NOT NULL,          -- ms epoch
  tier_hint       TEXT,                      -- approx elo of the seed lineage: IRON..CHALLENGER, NULL = unknown
  source          TEXT,                      -- 'probe' | 'featured'
  status          TEXT    NOT NULL,          -- 'live' | 'done' | 'remake' | 'failed' (result never found)
  game_duration   INTEGER,                   -- seconds (match-v5 info.gameDuration)
  game_version    TEXT,                      -- e.g. '16.23.734.1234' (match-v5 info.gameVersion)
  game_end        INTEGER,                   -- ms epoch (match-v5 info.gameEndTimestamp)
  result_attempts INTEGER NOT NULL DEFAULT 0,
  next_result_check INTEGER,                 -- ms epoch
  PRIMARY KEY (platform, game_id)
);

CREATE TABLE IF NOT EXISTS participants (
  platform          TEXT    NOT NULL,
  game_id           INTEGER NOT NULL,
  puuid             TEXT    NOT NULL,
  champion_id       INTEGER NOT NULL,
  team_id           INTEGER NOT NULL,        -- 100 / 200
  mastery_points    INTEGER,                 -- PRE-GAME mastery points; 0 when the API says "never played"
  mastery_level     INTEGER,
  mastery_last_play INTEGER,                 -- ms epoch from the mastery response (NULL if never played)
  mastery_status    TEXT,                    -- NULL (pending) | 'ok' | 'none' (404 => first game, points=0)
                                             -- | 'stale' (lastPlayTime >= game_start) | 'error'
  mastery_fetched_at INTEGER,
  win               INTEGER,                 -- 1/0, NULL until result known
  position          TEXT,                    -- match-v5 teamPosition: TOP JUNGLE MIDDLE BOTTOM UTILITY ('' if unknown)
  PRIMARY KEY (platform, game_id, puuid)
);

CREATE TABLE IF NOT EXISTS bans (
  platform TEXT NOT NULL, game_id INTEGER NOT NULL, team_id INTEGER NOT NULL,
  pick_turn INTEGER NOT NULL, champion_id INTEGER NOT NULL,   -- champion_id = -1 means no ban
  PRIMARY KEY (platform, game_id, team_id, pick_turn)
);

-- crawler-private tables (players/candidates/seed cursors/stats) may be added freely by the crawler.

CREATE VIEW IF NOT EXISTS samples AS
SELECT p.platform, p.game_id, g.region, g.game_start, g.game_version, g.tier_hint,
       p.champion_id, p.position, p.mastery_points, p.mastery_level, p.win
FROM participants p JOIN games g USING (platform, game_id)
WHERE g.status = 'done' AND g.queue_id = 420
  AND p.mastery_status IN ('ok','none') AND p.win IS NOT NULL;
```

The analysis pipeline must only read through the `samples` view (+ `games`/`bans` for counts and ban rate).

## 3. Dataset JSON contract (`/web/public/data/mastery.json`)

Produced by `analysis/build_dataset.py`, consumed by the website. All win rates are fractions (0.512), not percents.

```ts
interface Dataset {
  meta: {
    generatedAt: string;            // ISO timestamp
    synthetic: boolean;             // true for the fake/dev dataset
    queue: string;                  // "Ranked Solo/Duo"
    games: number;                  // distinct finished games used
    samples: number;                // participant rows used (≈ games*10)
    firstGameAt: string; lastGameAt: string;   // ISO dates of the oldest / newest game used
    patches: { patch: string; games: number }[];      // "16.23" (major.minor of gameVersion), most games first
    platforms: { platform: string; games: number }[];
    tiers: { tier: string; games: number }[];          // from tier_hint, 'UNKNOWN' allowed
    ddragonVersion: string;         // e.g. "16.23.1" for icon URLs
    bins: { lo: number; hi: number | null; label: string }[];   // mastery bins, see §3.1
    lowRange:  { lo: number; hi: number };   // definition of "low mastery"  (default lo 0,      hi 30000)
    highRange: { lo: number; hi: number | null }; // definition of "high mastery" (default lo 200000, hi null)
    curveGrid: number[];            // mastery values (points) where every curve is evaluated, log-spaced 1000..2_000_000
    method: string;                 // one-paragraph human description of the model for the About page
  };
  global: CurveBlock;               // all champions pooled
  champions: Champion[];            // every champion in Data Dragon, even with tiny samples
}

interface BinStat {                 // index-aligned with meta.bins
  n: number; wins: number;
  wr: number | null;                // raw wins/n (null if n == 0)
  lo95: number | null; hi95: number | null;   // Wilson 95% interval of the raw rate
  wrAdj: number | null;             // shrunk / model-based estimate (always present when the champ has any data)
}

interface RangeStat {               // a summary over a mastery range (first game, low, high)
  n: number;                        // raw sample count in the range
  wrRaw: number | null;             // raw win rate in the range
  wr: number | null;                // model-based (smoothed + partially pooled) estimate — USE THIS for rankings
  lo95: number | null; hi95: number | null;   // interval for `wr`
}

interface CurveBlock {
  n: number; wins: number; wr: number;
  bins: BinStat[];
  curve: { wr: number; lo: number; hi: number }[];   // index-aligned with meta.curveGrid (model fit + 95% band)
  firstGame: RangeStat;             // mastery == 0
  low: RangeStat;                   // mastery in lowRange (includes first games)
  high: RangeStat;                  // mastery in highRange
}

interface Champion extends CurveBlock {
  id: number;                       // numeric champion key (e.g. 266)
  key: string;                      // Data Dragon id, used in URLs and icon file names (e.g. "MonkeyKing")
  name: string;                     // display name ("Wukong")
  title: string;                    // "the Monkey King"
  tags: string[];                   // ["Fighter","Tank"]
  pickRate: number;                 // n / meta.games
  banRate: number;                  // games where banned / meta.games
  roles: { role: "TOP"|"JUNGLE"|"MIDDLE"|"BOTTOM"|"UTILITY"; share: number }[];  // share >= 0.05, sorted desc
  medianMastery: number;            // median pre-game mastery points of people playing it
  delta: number | null;             // high.wr - low.wr  ("mastery payoff", fraction)
  breakeven: number | null;         // smallest curveGrid mastery where curve.wr >= 0.5;
                                    // 0 = already >= 50% at the lowest grid point; null = never reaches 50%
  confidence: "high" | "medium" | "low";   // by n (e.g. >= 8000 / >= 2000 / below) — tune in analysis
}
```

### 3.1 Mastery bins (fixed)
| idx | lo | hi | label |
|---|---|---|---|
| 0 | 0 | 0 | First game |
| 1 | 1 | 5000 | <5k |
| 2 | 5000 | 15000 | 5k–15k |
| 3 | 15000 | 30000 | 15k–30k |
| 4 | 30000 | 60000 | 30k–60k |
| 5 | 60000 | 100000 | 60k–100k |
| 6 | 100000 | 200000 | 100k–200k |
| 7 | 200000 | 400000 | 200k–400k |
| 8 | 400000 | 800000 | 400k–800k |
| 9 | 800000 | null | 800k+ |

`lo` inclusive, `hi` exclusive (bin 0 is exactly 0).

### 3.2 Modelling requirements (analysis)
- Raw per-bin rates + Wilson intervals.
- Smooth curve per champion on x = log10(max(m, 1000)) with a separate first-game (m == 0) term:
  penalised logistic regression (P-splines / ridge), **partially pooled toward the global curve** so champions with
  little data fall back to "global shape + champion offset" instead of producing noise. 95% bands from the
  penalised-likelihood (Laplace) covariance.
- `low`/`high` RangeStats: average the champion's fitted curve over the **global** mastery distribution inside the
  range (so champions are comparable), interval via the delta method / covariance.
- No made-up numbers: when there is no data, values are null.

## 4. Website requirements (summary — see the web brief for the full version)
Look & feel inspired by drafter.lol: near-black background (#0b0b0b), panels #161616/#1c1c1c with 1px #262626 borders,
rounded 10–14px, display font Hubot Sans (tight negative tracking, weight ~600), body Mona Sans, muted grey text,
pastel tier colours (S #ff7f7f, A #ffbf7f, B #ffdf80, C #bfff7f, D #7fbfff, F #bf7fff), small pill buttons, a slim
floating nav. Own brand ("Mastery Curve"), not a copy of drafter's logo or text.
Pages: Overview (tier list by selectable metric, role filter, quadrant scatter, leaderboards, sortable table),
Champion page (winrate-vs-mastery chart, bins, comparison overlay), About/Methodology, global search.
Champion icons: `https://ddragon.leagueoflegends.com/cdn/${meta.ddragonVersion}/img/champion/${key}.png`.
