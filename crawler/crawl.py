"""Mastery Curve crawler — Ranked Solo/Duo games sampled *live* so champion mastery is the exact pre-game value.

  python crawler/crawl.py check                      verify key, platforms, learned rate limits
  python crawler/crawl.py run [--platforms all] [--hours H] [--max-games N] [--db data/crawl.sqlite]
  python crawler/crawl.py stats [--db data/crawl.sqlite]

Pipeline per platform (dev key budget ~0.77 req/s per routing value, priorities high -> low):
  1. mastery lookups for participants of live games      (champion-mastery-v4 by-champion; 404 => first game)
  2. featured-games poll (403 for dev keys -> disabled)   (spectator-v5)
  3. ladder pages feeding the discovery queues            (league-v4)
  4. probes of candidates                                 (spectator-v5 by-puuid; 404 = not in game)
Per region: (1) match-v5 result checks ordered by due time, (2)+(3) active-session discovery with spare budget:
ladder seed -> match-ids (recent ranked game?) -> match detail -> if it just ended, its 10 players become post-game
candidates. When one of our games finishes its 10 participants become candidates too (most players chain games),
so the crawl snowballs into a steady stream of live games.
"""
from __future__ import annotations

import argparse
import asyncio
import bisect
import heapq
import itertools
import json
import random
import sqlite3
import sys
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from db import Database  # noqa: E402
from riot import (DEFAULT_PLATFORMS, KEY_INVALID_MSG, PLATFORM_REGION, PLATFORMS, SPECTATOR_HIDDEN,  # noqa: E402
                  Clock, Job, KeyInvalid, RiotClient, load_key)

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "data" / "crawl.sqlite"
LOG_PATH = ROOT / "data" / "crawl.log"
STOP_FILE = ROOT / "data" / "STOP"
STOP_NOW_FILE = ROOT / "data" / "STOP_NOW"

MIN = 60.0
QUEUE_SOLO = 420
FIRST_CHECK = 33 * MIN          # first match-v5 attempt after game start (median game 31 min; 26 min wasted ~1.5
                                # extra calls per game on 404s; candidates are best probed 20-25 min after the end,
                                # so learning the result a few minutes later costs no yield)
RESULT_RETRY = 5 * MIN          # base retry interval (stretches with regional backlog)
GIVE_UP = 110 * MIN             # after game start -> 'failed'
BUSY_FOR = 60 * MIN             # participants of a live game are not probed for this long (cleared on result)
MASTERY_MAX_LAG = 50 * MIN      # game started longer ago than this -> mastery would be post-game, don't spend a call
DELAY_EDGES_MIN = [3, 6, 9, 12, 16, 20, 25, 32, 45, 60, 90]   # probe-delay buckets (minutes after previous game end)
SNOW_PRIOR = [0.22, 0.32, 0.32, 0.28, 0.22, 0.18, 0.14, 0.10, 0.06, 0.04]   # 45-90 min: still >100x a cold seed
GOOD_BUCKETS = 7                # buckets below 32 min count as "ready" candidates for the discovery throttle
# Players who already chained games keep chaining: share found in their next game (db, 500k rows) by streak
# 0/1/2/3+ = 27/32/38/47%. Streak is part of the candidate class so the greedy picks them first.
STREAK_CAP = 2
STREAK_PRIOR = [1.0, 1.17, 1.5]
STREAK_GAP = 30 * MIN           # previous game ended at most this long before the next one started -> chained
SNOW_MAX_PROBES = 5
SNOW_COOLDOWN = 5 * MIN
SEED_PRIOR = 0.01               # real API: ~1.4% of random ladder players are in a game, ~40% of those in 420
SEED_MAX_PROBES = 2
SEED_COOLDOWN = 20 * MIN
OTHER_QUEUE_GUESS = 30 * MIN    # probed player is in a non-420 game: assume it ends ~30 min after start
FEATURED_EVERY = 600.0          # featured games are free but unrated (no tier) -> poll sparingly, never snowball
SEED_LOW_WATER = 40
SEED_MIN_GAP = 15.0
SEED_BALANCE_EVERY = 5 * MIN    # extra ladder page for the most under-sampled tier at most this often
POOL_CAP = 40000
EXPLORE = 0.08
SEED_SHARE = 0.015              # share of probes spent on cold ladder seeds (exploration only)
SEED_TO_POOL = 0.05             # share of ladder entries that become direct-probe seeds; the rest go to discovery
PRIOR_K = 20.0
# Active-session discovery (regional route, below result checks): seed -> match-ids (last DISC_WINDOW_MIN of starts,
# count=1) -> match detail -> if it ended recently, its 10 players become post-game candidates (same schedule as
# participants of our own finished games). Players with no ranked game started in the window are dropped for free.
DISC_WINDOW_MIN = 75            # startTime window for match-ids (covers games that ended up to ~45 min ago)
DISC_FRESH_MIN = 25             # ended within this -> "fresh" (probes at end + 4/9/15/25 min like post-result)
DISC_KEEP_MIN = 45              # ended 25..45 min ago -> still added (lands in the late, low-yield delay buckets)
DISC_READY_CAP = 120            # platform already has this many probe-ready snowball candidates -> don't discover
DISC_MASTERY_CAP = 30           # platform mastery backlog above this -> don't discover
DISC_RESERVE = 6                # regional 120 s-window slots kept free for result checks (+ checks due within 60 s)
DISC_Q_LOW = 150                # fetch another ladder page when a platform's discovery queue drops below this
DISC_Q_CAP = 1500               # per tier group

TIERS = ["IRON", "BRONZE", "SILVER", "GOLD", "PLATINUM", "EMERALD", "DIAMOND"]
DIVISIONS = ["I", "II", "III", "IV"]
APEX = [("challengerleagues", "CHALLENGER"), ("grandmasterleagues", "GRANDMASTER"), ("masterleagues", "MASTER")]
# Snowball lineages stay near their seed's MMR, so without balancing the sample's elo mix would be an accident of
# the first seeds. Candidate choice and seeding are steered toward the ranked-population tier distribution.
TIER_TARGET = {"IRON": 0.07, "BRONZE": 0.17, "SILVER": 0.19, "GOLD": 0.19, "PLATINUM": 0.16, "EMERALD": 0.13,
               "DIAMOND": 0.07, "APEX": 0.02}
UNKNOWN_TIER_WEIGHT = 0.5


def tier_group(tier: Optional[str]) -> str:
    if tier in TIER_TARGET:
        return tier  # type: ignore[return-value]
    if tier in ("MASTER", "GRANDMASTER", "CHALLENGER"):
        return "APEX"
    return "UNKNOWN"


# ----------------------------------------------------------------------------------------------------------------
class Logger:
    def __init__(self, path: Optional[Path]):
        self.path = path
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)

    def __call__(self, msg: str) -> None:
        line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
        print(line, flush=True)
        if self.path:
            try:
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except OSError:
                pass


@dataclass
class Cand:
    puuid: str
    ref: Optional[float]        # end time of the game that made them a candidate (None = ladder seed)
    misses: int
    tier: Optional[str]
    source: str                 # snow | chain | seed | disc
    key: tuple = ()
    streak: int = 0             # consecutive chained games observed (see STREAK_*)


@dataclass
class GameState:
    platform: str
    game_id: int
    region: str
    start_ref: float
    start_known: bool
    tier: Optional[str]
    parts: dict[str, int]
    mastery: dict[str, tuple[str, int]] = field(default_factory=dict)   # puuid -> (status, fetched_at ms)
    attempts: int = 0
    deadline: float = 0.0
    source: str = "probe"
    streak: dict[str, int] = field(default_factory=dict)                 # puuid -> streak entering this game


class HitStats:
    """Beta-smoothed probe yield (new ranked game found per probe) by candidate class."""

    def __init__(self) -> None:
        self.d: dict[str, list[int]] = {}

    @staticmethod
    def prior(key: str) -> float:
        parts = key.split(":")
        if parts[0] == "seed":
            return SEED_PRIOR * 0.6 ** int(parts[1])
        b = min(int(parts[1]), len(SNOW_PRIOR) - 1)
        s = int(parts[3][1:]) if len(parts) > 3 else 0
        return min(0.9, SNOW_PRIOR[b] * 0.75 ** int(parts[2]) * STREAK_PRIOR[min(s, STREAK_CAP)])

    def expected(self, key: str) -> float:
        h, t = self.d.get(key, (0, 0))
        return (h + self.prior(key) * PRIOR_K) / (t + PRIOR_K)

    def add(self, key: str, hit: bool) -> None:
        v = self.d.setdefault(key, [0, 0])
        v[0] += int(hit)
        v[1] += 1


# ----------------------------------------------------------------------------------------------------------------
class CandidatePool:
    """Players worth probing on one platform, bucketed by (minute their last game ended, misses, tier group)."""

    def __init__(self, crawler: "Crawler", platform: str):
        self.c = crawler
        self.platform = platform
        self.info: dict[str, Cand] = {}
        self.buckets: dict[tuple, deque[str]] = {}
        self.cool: list[tuple[float, int, str, tuple]] = []
        self._seq = itertools.count()
        self._last_prune = 0.0

    def __len__(self) -> int:
        return len(self.info)

    @staticmethod
    def _key(c: Cand) -> tuple:
        tg = tier_group(c.tier)
        if c.ref is None:
            return ("seed", 0, min(c.misses, 2), tg, 0)
        return ("snow", int(c.ref // 60), min(c.misses, 3), tg, min(c.streak, STREAK_CAP))

    def _put(self, c: Cand) -> None:
        c.key = self._key(c)
        self.buckets.setdefault(c.key, deque()).append(c.puuid)

    def add_snow(self, puuid: str, ref: float, tier: Optional[str], source: str = "snow", streak: int = 0) -> None:
        old = self.info.get(puuid)
        if old is not None and old.ref is not None and old.ref >= ref:
            return
        c = Cand(puuid, ref, 0, tier if tier else (old.tier if old else None), source, streak=streak)
        self.info[puuid] = c
        self._put(c)

    def add_seed(self, puuid: str, tier: Optional[str]) -> None:
        if puuid in self.info:
            return
        c = Cand(puuid, None, 0, tier, "seed")
        self.info[puuid] = c
        self._put(c)

    def restore(self, puuid: str, ref: Optional[float], misses: int, tier: Optional[str], source: str,
                streak: int = 0) -> None:
        c = Cand(puuid, ref, misses, tier, source or ("seed" if ref is None else "snow"), streak=streak or 0)
        self.info[puuid] = c
        self._put(c)

    def discard(self, puuid: str) -> None:
        self.info.pop(puuid, None)

    def miss(self, c: Cand, now: float) -> None:
        if self.info.get(c.puuid) is not c:
            return
        c.misses += 1
        limit, cool = (SEED_MAX_PROBES, SEED_COOLDOWN) if c.ref is None else (SNOW_MAX_PROBES, SNOW_COOLDOWN)
        if c.misses >= limit:
            del self.info[c.puuid]
            return
        c.key = self._key(c)
        heapq.heappush(self.cool, (now + cool, next(self._seq), c.puuid, c.key))

    def _promote(self, now: float) -> None:
        while self.cool and self.cool[0][0] <= now:
            _, _, puuid, key = heapq.heappop(self.cool)
            c = self.info.get(puuid)
            if c is not None and c.key == key:
                self.buckets.setdefault(key, deque()).append(puuid)

    def _drop_bucket(self, key: tuple) -> None:
        for p in self.buckets.pop(key):
            c = self.info.get(p)
            if c is not None and c.key == key:
                del self.info[p]

    def _prune(self, now: float) -> None:
        self._last_prune = now
        cutoff = int((now - DELAY_EDGES_MIN[-1] * MIN) // 60)
        for key in [k for k in self.buckets if k[0] == "snow" and k[1] < cutoff]:
            self._drop_bucket(key)
        for key in [k for k, dq in self.buckets.items() if not dq]:
            del self.buckets[key]
        if len(self.info) > POOL_CAP:            # drop seeds first, then the oldest snowball buckets
            for key in sorted(self.buckets, key=lambda k: (k[0] == "snow", k[1])):
                if len(self.info) <= POOL_CAP * 0.9:
                    break
                self._drop_bucket(key)

    def _class(self, key: tuple, now: float) -> Optional[str]:
        if key[0] == "seed":
            return f"seed:{key[2]}"
        delay_min = now / 60.0 - key[1] - 0.5
        if delay_min < DELAY_EDGES_MIN[0]:
            return None
        b = bisect.bisect_right(DELAY_EDGES_MIN, delay_min) - 1
        if b >= len(DELAY_EDGES_MIN) - 1:
            return None
        return f"snow:{b}:{key[2]}" + (f":s{key[4]}" if key[4] else "")   # streak-0 keys keep their old names

    def available(self, now: float, tg: Optional[str] = None) -> int:
        self._promote(now)
        return sum(len(dq) for k, dq in self.buckets.items()
                   if dq and (tg is None or k[3] == tg) and self._class(k, now) is not None)

    def ready(self, now: float) -> int:
        """Good snowball (post-game, < 32 min) candidates that are probe-eligible now or within a few minutes."""
        self._promote(now)
        soon = now + DELAY_EDGES_MIN[0] * MIN
        oldest = int((now - DELAY_EDGES_MIN[GOOD_BUCKETS] * MIN) // 60)
        return sum(len(dq) for k, dq in self.buckets.items()
                   if dq and k[0] == "snow" and k[1] >= oldest and self._class(k, soon) is not None)

    def pop(self, now: float) -> Optional[tuple[Cand, str]]:
        self._promote(now)
        if now - self._last_prune > 30:
            self._prune(now)
        weights = self.c.tier_weights(self.platform)
        seeds_only = random.random() < SEED_SHARE and any(
            dq for k, dq in self.buckets.items() if k[0] == "seed")
        for _ in range(8):
            options = []
            for key, dq in self.buckets.items():
                if not dq or (seeds_only and key[0] != "seed"):
                    continue
                cls = self._class(key, now)
                if cls is not None:
                    score = self.c.hits.expected(cls) * weights.get(key[3], UNKNOWN_TIER_WEIGHT)
                    options.append((score, key[1], key, cls))
            if not options:
                return None
            if random.random() < EXPLORE:
                _, _, key, cls = random.choice(options)
            else:
                _, _, key, cls = max(options, key=lambda o: (o[0], o[1]))
            dq = self.buckets[key]
            while dq:
                p = dq.pop()
                c = self.info.get(p)
                if c is None or c.key != key:
                    continue
                if self.c.is_busy(self.platform, p, now):
                    del self.info[p]                # will come back as a candidate when that game ends
                    continue
                return c, cls
            del self.buckets[key]
        return None


# ----------------------------------------------------------------------------------------------------------------
class SeedPlanner:
    """Picks ladder pages (league-v4) for a requested tier group, avoiding pages fetched recently."""

    def __init__(self, fetched: dict[str, int]):
        self.fetched = fetched
        self.apex_cycle = itertools.cycle(APEX)

    def next(self, now_ms: int, tg: str) -> tuple[str, str, Optional[dict], str]:
        if tg == "APEX":
            for _ in range(len(APEX)):
                slug, tier = next(self.apex_cycle)
                key = f"apex:{tier}"
                if now_ms - self.fetched.get(key, 0) > 6 * 3600 * 1000:
                    return key, f"/lol/league/v4/{slug}/by-queue/RANKED_SOLO_5x5", None, tier
            tg = "DIAMOND"                              # all apex leagues fetched recently
        tier = tg if tg in TIERS else random.choice(TIERS)
        div, page = random.choice(DIVISIONS), 1
        for _ in range(16):
            div = random.choice(DIVISIONS)
            page = random.randint(1, 3 if tier == "DIAMOND" else 8)
            if now_ms - self.fetched.get(f"{tier}:{div}:{page}", 0) > 24 * 3600 * 1000:
                break
        return (f"{tier}:{div}:{page}", f"/lol/league/v4/entries/RANKED_SOLO_5x5/{tier}/{div}", {"page": page},
                tier)


# ----------------------------------------------------------------------------------------------------------------
# sources (pulled by the route dispatchers)
class MasterySource:
    method = "mastery"

    def __init__(self, c: "Crawler", platform: str):
        self.c, self.p = c, platform

    def pop(self, now: float) -> Optional[Job]:
        q = self.c.mastery_q[self.p]
        while q:
            gkey, puuid, champ = q.popleft()
            g = self.c.live.get(gkey)
            if g is None or now - g.start_ref > MASTERY_MAX_LAG:
                self.c.on_mastery(gkey, puuid, -2, None)       # too late to be a pre-game value
                continue
            return Job("mastery",
                       f"/lol/champion-mastery/v4/champion-masteries/by-puuid/{puuid}/by-champion/{champ}",
                       partial(self.c.on_mastery, gkey, puuid))
        return None


class FeaturedSource:
    method = "featured"

    def __init__(self, c: "Crawler", platform: str):
        self.c, self.p = c, platform
        self.next_at = 0.0

    def pop(self, now: float) -> Optional[Job]:
        if not self.c.discovering or self.c.args.no_featured or now < self.next_at:
            return None
        self.next_at = now + FEATURED_EVERY
        return Job("featured", "/lol/spectator/v5/featured-games", partial(self.c.on_featured, self.p))


class SeedSource:
    """Ladder pages (league-v4) feed the discovery queues; tier choice follows the balancing weights."""
    method = "league"

    def __init__(self, c: "Crawler", platform: str, planner: SeedPlanner):
        self.c, self.p, self.planner = c, platform, planner
        self.next_at = 0.0
        self.next_balance = 0.0

    def pop(self, now: float) -> Optional[Job]:
        if not self.c.discovering or now < self.next_at:
            return None
        weights = self.c.tier_weights(self.p)
        queues = self.c.disc_seeds[self.p]
        tg = None
        if sum(len(q) for q in queues.values()) < DISC_Q_LOW:
            groups = list(TIER_TARGET)
            tg = random.choices(groups, [TIER_TARGET[g] * weights[g] for g in groups])[0]
        elif now >= self.next_balance:
            self.next_balance = now + SEED_BALANCE_EVERY
            worst = max(TIER_TARGET, key=lambda g: weights[g])
            if weights[worst] >= 1.5 and len(queues.get(worst, ())) < 30:
                tg = worst
        if tg is None:
            return None
        self.next_at = now + SEED_MIN_GAP
        key, path, params, tier = self.planner.next(self.c.clock.now_ms(), tg)
        return Job("league", path, partial(self.c.on_seed, self.p, key, tier), params=params)


class ProbeSource:
    method = "spectator"

    def __init__(self, c: "Crawler", platform: str):
        self.c, self.p = c, platform

    def pop(self, now: float) -> Optional[Job]:
        if not self.c.discovering:
            return None
        pool = self.c.pools[self.p]
        r = pool.pop(now)
        if r is None:
            # nothing worth probing: spend otherwise idle budget on one ladder seed. The most active end of the
            # queue (sorted by games this season): the least active end measured 0.03% yield over 106k probes.
            seed = self.c.take_seed(self.p, now, coldest=False)
            if seed is None:
                return None
            puuid, tier = seed
            cand = Cand(puuid, None, SEED_MAX_PROBES - 1, tier, "seed")   # a miss drops it
            cand.key = pool._key(cand)
            pool.info[puuid] = cand
            r = (cand, "seed:3")                                          # own class: fallback probes
        cand, cls = r
        return Job("spectator", f"/lol/spectator/v5/active-games/by-summoner/{cand.puuid}",
                   partial(self.c.on_probe, self.p, cand, cls))


class ResultSource:
    method = "match"

    def __init__(self, c: "Crawler", region: str):
        self.c, self.r = c, region
        self.lag_ema = 0.0

    def pop(self, now: float) -> Optional[Job]:
        h = self.c.result_heap[self.r]
        while h and h[0][0] <= now:
            due, _, gkey = heapq.heappop(h)
            g = self.c.live.get(gkey)
            if g is None:
                continue
            self.lag_ema = 0.9 * self.lag_ema + 0.1 * (now - due)
            return Job("match", f"/lol/match/v5/matches/{g.platform}_{g.game_id}",
                       partial(self.c.on_result, gkey))
        return None


class _DiscoveryBase:
    """Regional-route discovery jobs; only run with spare regional budget (result checks always come first)."""
    method = "match"

    def __init__(self, c: "Crawler", region: str):
        self.c, self.r = c, region

    def headroom(self, now: float) -> bool:
        if not self.c.discovering or self.c.args.no_discovery:
            return False
        route = self.c.client.routes.get(self.r)
        if route is None:
            return False
        w = max(route.app.windows, key=lambda x: x.span, default=None)
        if w is None:
            return True
        w.prune(now)
        due_soon = sum(1 for d, _, _ in self.c.result_heap[self.r] if d <= now + 60)
        return len(w.events) + route.app.inflight + DISC_RESERVE + due_soon < w.cap


class DiscoveryDetailSource(_DiscoveryBase):
    method = "match"

    def pop(self, now: float) -> Optional[Job]:
        q = self.c.disc_details[self.r]
        if not q or not self.headroom(now):
            return None
        platform, mid, tier = q.popleft()
        return Job("match", f"/lol/match/v5/matches/{mid}", partial(self.c.on_disc_match, platform, mid, tier))


class DiscoveryIdsSource(_DiscoveryBase):
    method = "matchids"

    def pop(self, now: float) -> Optional[Job]:
        if not self.headroom(now):
            return None
        targets = {p: self.c.disc_target(p, now) for p in self.c.region_platforms[self.r]}
        plats = [p for p, t in targets.items() if t is not None]
        if not plats:
            return None
        plats.sort(key=lambda p: (targets[p] != "ANY", self.c.pools[p].ready(now)))
        for p in plats:
            seed = self.c.take_seed(p, now, coldest=False, only=None if targets[p] == "ANY" else targets[p])
            if seed is None:
                continue
            puuid, tier = seed
            return Job("matchids", f"/lol/match/v5/matches/by-puuid/{puuid}/ids",
                       partial(self.c.on_disc_ids, p, puuid, tier),
                       params={"queue": QUEUE_SOLO, "startTime": int(now - DISC_WINDOW_MIN * MIN), "count": 1})
        return None


# ----------------------------------------------------------------------------------------------------------------
class Crawler:
    def __init__(self, args: argparse.Namespace, client: RiotClient, db: Database, clock: Clock, log: Logger,
                 platforms: list[str]):
        self.args, self.client, self.db, self.clock, self.log = args, client, db, clock, log
        self.platforms = platforms
        self.regions = sorted({PLATFORM_REGION[p] for p in platforms})
        self.discovering = True
        self.hits = HitStats()
        self.pools = {p: CandidatePool(self, p) for p in platforms}
        self.mastery_q: dict[str, deque] = {p: deque() for p in platforms}
        self.busy: dict[str, dict[str, float]] = {p: {} for p in platforms}
        self.result_heap: dict[str, list] = {r: [] for r in self.regions}
        self.result_src: dict[str, ResultSource] = {}
        self.live: dict[tuple[str, int], GameState] = {}
        self.known: set[tuple[str, int]] = set()
        self._seq = itertools.count()
        self.started_at = clock.now()
        # counters (this run)
        self.n = dict(games_found=0, games_done=0, remakes=0, failed=0, probes=0, probe_hits=0, in_game=0,
                      samples=0, first_games=0, m_ok=0, m_none=0, m_stale=0, m_error=0, featured_games=0, seeds=0)
        self.base_samples = 0
        self.base_done = 0
        self.sample_events: deque[tuple[float, int]] = deque()
        self.tier_counts: dict[str, dict[str, int]] = {p: {} for p in platforms}
        self._tw_cache: dict[str, tuple[float, dict[str, float]]] = {}
        self.rate_window_start = clock.now()
        # active-session discovery
        self.region_platforms = {r: [p for p in platforms if PLATFORM_REGION[p] == r] for r in self.regions}
        self.disc_seeds: dict[str, dict[str, deque]] = {p: {} for p in platforms}   # platform -> tier group -> seeds
        self.disc_details: dict[str, deque] = {r: deque() for r in self.regions}    # region -> (plat, match, tier)
        self.seen_matches: set[str] = set()
        self.dn = dict(ids=0, ids_empty=0, ids_dup=0, ids_err=0, details=0, fresh=0, late=0, old=0, cands=0)
        self.src_stats: dict[str, list[int]] = {}       # candidate source -> [new ranked games found, probes]

    # ---------------------------------------------------------------- helpers
    def now(self) -> float:
        return self.clock.now()

    def take_seed(self, platform: str, now: float, coldest: bool,
                  only: Optional[str] = None) -> Optional[tuple[str, Optional[str]]]:
        """Next ladder seed for discovery (most active first) or, with coldest=True, for a direct cold probe."""
        queues = self.disc_seeds[platform]
        weights = self.tier_weights(platform)
        pool = self.pools[platform]
        for _ in range(30):
            groups = [g for g, q in queues.items() if q and (only is None or g == only)]
            if not groups:
                return None
            tg = random.choices(groups, [TIER_TARGET.get(g, 0.02) * weights.get(g, UNKNOWN_TIER_WEIGHT)
                                         for g in groups])[0]
            puuid, tier = queues[tg].pop() if coldest else queues[tg].popleft()
            if self.is_busy(platform, puuid, now) or puuid in pool.info:
                continue
            return puuid, tier
        return None

    def disc_target(self, platform: str, now: float) -> Optional[str]:
        """'ANY' if the platform needs more post-game candidates, a tier group if only that (under-sampled) tier
        lacks candidates, None if discovery would fetch matches we can't use right now."""
        if len(self.mastery_q[platform]) >= DISC_MASTERY_CAP or not any(self.disc_seeds[platform].values()):
            return None
        pool = self.pools[platform]
        if pool.ready(now) < DISC_READY_CAP:
            return "ANY"
        weights = self.tier_weights(platform)
        worst = max(TIER_TARGET, key=lambda g: weights[g])
        if weights[worst] >= 1.5 and self.disc_seeds[platform].get(worst) and pool.available(now, worst) < 10:
            return worst
        return None

    def tier_weights(self, platform: str) -> dict[str, float]:
        """target share / observed share of games per tier group (clipped), recomputed at most every 10 s."""
        now = self.now()
        hit = self._tw_cache.get(platform)
        if hit is not None and now - hit[0] < 10:
            return hit[1]
        counts = self.tier_counts[platform]
        total = sum(counts.get(g, 0) for g in TIER_TARGET)
        w: dict[str, float] = {}
        for g, target in TIER_TARGET.items():
            if total < 30 or self.args.no_tier_balance:
                w[g] = 1.0
            else:
                obs = (counts.get(g, 0) + 1) / (total + len(TIER_TARGET))
                w[g] = min(2.0, max(0.5, (target / obs) ** 0.5))
        w["UNKNOWN"] = UNKNOWN_TIER_WEIGHT
        self._tw_cache[platform] = (now, w)
        return w

    def is_busy(self, platform: str, puuid: str, now: float) -> bool:
        return self.busy[platform].get(puuid, 0.0) > now

    def kick(self, route: str) -> None:
        r = self.client.routes.get(route)
        if r is not None:
            r.kick()

    def schedule_result(self, gkey: tuple[str, int], due: float) -> None:
        g = self.live[gkey]
        heapq.heappush(self.result_heap[g.region], (due, next(self._seq), gkey))
        self.db.exec("UPDATE games SET next_result_check=?, result_attempts=? WHERE platform=? AND game_id=?",
                     (int(due * 1000), g.attempts, g.platform, g.game_id))

    # ---------------------------------------------------------------- game registration
    def register_game(self, platform: str, data: dict, tier: Optional[str], source: str,
                      probed: Optional[Cand] = None) -> bool:
        try:
            gid = int(data["gameId"])
        except (KeyError, TypeError, ValueError):
            return False
        if data.get("gameQueueConfigId") != QUEUE_SOLO:
            return False
        gkey = (platform, gid)
        if gkey in self.known:
            return False
        self.known.add(gkey)
        now = self.now()
        now_ms = int(now * 1000)
        gst = int(data.get("gameStartTime") or 0)
        glen = int(data.get("gameLength") or 0)
        start_ref = gst / 1000.0 if gst > 0 else now - max(0, glen)
        parts = [(p["puuid"], int(p["championId"]), int(p.get("teamId") or 0))
                 for p in data.get("participants", []) if p.get("puuid") and not p.get("bot")]
        region = PLATFORM_REGION[platform]
        due = max(now + 2 * MIN, start_ref + FIRST_CHECK)
        self.db.exec("INSERT OR IGNORE INTO games (platform, game_id, match_id, region, queue_id, game_start, "
                     "discovered_at, tier_hint, source, status, result_attempts, next_result_check) "
                     "VALUES (?,?,?,?,?,?,?,?,?,'live',0,?)",
                     (platform, gid, f"{platform}_{gid}", region, QUEUE_SOLO, gst or None, now_ms, tier, source,
                      int(due * 1000)))
        for puuid, champ, team in parts:
            self.db.exec("INSERT OR IGNORE INTO participants (platform, game_id, puuid, champion_id, team_id) "
                         "VALUES (?,?,?,?,?)", (platform, gid, puuid, champ, team))
        for b in data.get("bannedChampions") or []:
            try:
                self.db.exec("INSERT OR IGNORE INTO bans (platform, game_id, team_id, pick_turn, champion_id) "
                             "VALUES (?,?,?,?,?)", (platform, gid, int(b["teamId"]), int(b["pickTurn"]),
                                                    int(b["championId"])))
            except (KeyError, TypeError, ValueError):
                pass
        g = GameState(platform, gid, region, start_ref, gst > 0, tier, {p: ch for p, ch, _ in parts},
                      deadline=start_ref + GIVE_UP, source=source)
        self.live[gkey] = g
        busy, pool, mq = self.busy[platform], self.pools[platform], self.mastery_q[platform]
        for puuid, _, _ in parts:          # a pending post-game candidate that is in this game has chained
            c = probed if probed is not None and probed.puuid == puuid else pool.info.get(puuid)
            if c is not None and c.ref is not None and start_ref - c.ref <= STREAK_GAP:
                g.streak[puuid] = c.streak + 1
        for puuid, champ, _ in parts:
            busy[puuid] = start_ref + BUSY_FOR
            pool.discard(puuid)
            mq.append((gkey, puuid, champ))
        self.schedule_result(gkey, due)
        self.n["games_found"] += 1
        tc = self.tier_counts[platform]
        tc[tier_group(tier)] = tc.get(tier_group(tier), 0) + 1
        self.kick(platform)
        return True

    # ---------------------------------------------------------------- handlers
    def on_mastery(self, gkey: tuple[str, int], puuid: str, status: int, data: Any) -> None:
        g = self.live.get(gkey)
        now_ms = self.clock.now_ms()
        pts = lvl = last = None
        if status == 200 and isinstance(data, dict):
            pts = int(data.get("championPoints") or 0)
            lvl = int(data.get("championLevel") or 0)
            last = data.get("lastPlayTime")
            st = "ok"
            if g is not None and last is not None and int(last) >= int(g.start_ref * 1000) - \
                    int(self.args.stale_margin_min * 60000):
                st = "stale"
        elif status == 404:
            pts, lvl, st = 0, 0, "none"
        elif status == -2:
            st = "stale"
        else:
            st = "error"
        if g is None and st in ("ok", "none"):
            st = "stale"         # the result arrived (game over) while this lookup was in flight
        if g is not None:
            g.mastery[puuid] = (st, now_ms)
        self.n[{"ok": "m_ok", "none": "m_none", "stale": "m_stale", "error": "m_error"}[st]] += 1
        self.db.exec("UPDATE participants SET mastery_points=?, mastery_level=?, mastery_last_play=?, "
                     "mastery_status=?, mastery_fetched_at=? WHERE platform=? AND game_id=? AND puuid=?",
                     (pts, lvl, last, st, now_ms, gkey[0], gkey[1], puuid))

    def on_probe(self, platform: str, cand: Cand, cls: str, status: int, data: Any) -> None:
        now = self.now()
        pool = self.pools[platform]
        self.n["probes"] += 1
        if status == 200 and isinstance(data, dict):
            self.n["in_game"] += 1
            if data.get("gameQueueConfigId") == QUEUE_SOLO:
                new = self.register_game(platform, data, cand.tier, "probe", probed=cand)
                pool.discard(cand.puuid)
            else:
                pool.discard(cand.puuid)
                new = False
                gst = int(data.get("gameStartTime") or 0)
                start = gst / 1000.0 if gst > 0 else now - max(0, int(data.get("gameLength") or 0))
                end_guess = start + OTHER_QUEUE_GUESS
                self.busy[platform][cand.puuid] = end_guess
                pool.add_snow(cand.puuid, end_guess, cand.tier, "chain", streak=cand.streak)
            self.hits.add(cls, new)
            self._src_add(cand.source, new)
            if new:
                self.n["probe_hits"] += 1
        elif status == 404:
            self.hits.add(cls, False)
            self._src_add(cand.source, False)
            pool.miss(cand, now)
        else:
            pool.discard(cand.puuid)

    def _src_add(self, source: str, hit: bool) -> None:
        v = self.src_stats.setdefault(source, [0, 0])
        v[0] += int(hit)
        v[1] += 1

    def on_featured(self, platform: str, status: int, data: Any) -> None:
        if status == 403:   # development/personal keys are not allowed to use featured-games
            if not self.args.no_featured:
                self.args.no_featured = True
                self.log("featured-games forbidden for this key (403) - disabled")
            return
        if status != 200 or not isinstance(data, dict):
            return
        for game in data.get("gameList") or []:
            pid = game.get("platformId")
            if pid and pid != platform:
                continue
            if self.register_game(platform, game, None, "featured"):
                self.n["featured_games"] += 1

    def on_seed(self, platform: str, key: str, tier: str, status: int, data: Any) -> None:
        planner_fetched = self.seed_planners[platform].fetched
        planner_fetched[key] = self.clock.now_ms()
        entries: list = []
        if status == 200:
            if isinstance(data, list):
                entries = data
            elif isinstance(data, dict):
                entries = data.get("entries") or []
                tier = data.get("tier") or tier
        pool = self.pools[platform]
        now = self.now()
        # active players first: weighted random order by games played this season (Efraimidis-Spirakis keys)
        keyed = []
        for e in entries:
            if not isinstance(e, dict) or e.get("inactive") or not e.get("puuid"):
                continue
            games = max(1, int(e.get("wins") or 0) + int(e.get("losses") or 0))
            keyed.append((random.random() ** (1.0 / games), e))
        keyed.sort(key=lambda t: t[0], reverse=True)
        added = 0
        for _, e in keyed:
            puuid = e["puuid"]
            if self.is_busy(platform, puuid, now) or puuid in pool.info:
                continue
            t = e.get("tier") or tier
            if random.random() < SEED_TO_POOL:
                pool.add_seed(puuid, t)                                  # small direct-probe exploration share
            else:
                q = self.disc_seeds[platform].setdefault(tier_group(t), deque())
                if len(q) < DISC_Q_CAP:
                    q.append((puuid, t))
            added += 1
        self.n["seeds"] += added
        self.db.exec("INSERT OR REPLACE INTO seed_cursor (platform, key, fetched_at, entries) VALUES (?,?,?,?)",
                     (platform, key, self.clock.now_ms(), added))

    def on_disc_ids(self, platform: str, puuid: str, tier: Optional[str], status: int, data: Any) -> None:
        self.dn["ids"] += 1
        if status != 200 or not isinstance(data, list):
            self.dn["ids_err"] += 1
            return
        if not data:
            self.dn["ids_empty"] += 1               # no ranked game started recently: not in a session, drop
            return
        mid = str(data[0])
        plat, _, gid = mid.partition("_")
        if mid in self.seen_matches or (gid.isdigit() and (plat, int(gid)) in self.known):
            self.dn["ids_dup"] += 1
            return
        self.seen_matches.add(mid)
        self.db.exec("INSERT OR IGNORE INTO seen_matches (match_id, seen_at) VALUES (?,?)", (mid, self.clock.now_ms()))
        self.disc_details[PLATFORM_REGION[platform]].append((platform, mid, tier))

    def on_disc_match(self, platform: str, mid: str, tier: Optional[str], status: int, data: Any) -> None:
        self.dn["details"] += 1
        info = data.get("info") if (status == 200 and isinstance(data, dict)) else None
        if not info or info.get("queueId") not in (None, QUEUE_SOLO):
            return
        start_ms = int(info.get("gameStartTimestamp") or 0)
        end_ms = int(info.get("gameEndTimestamp") or 0) or (start_ms + int(info.get("gameDuration") or 0) * 1000)
        if not end_ms:
            return
        now = self.now()
        age_min = (now - end_ms / 1000.0) / 60.0
        if age_min <= DISC_FRESH_MIN:
            self.dn["fresh"] += 1
        elif age_min <= DISC_KEEP_MIN:
            self.dn["late"] += 1
        else:
            self.dn["old"] += 1
            return
        pool = self.pools[platform]
        for p in info.get("participants") or []:
            puuid = p.get("puuid")
            if puuid and not self.is_busy(platform, puuid, now):
                before = pool.info.get(puuid)
                pool.add_snow(puuid, end_ms / 1000.0, tier, "disc")
                if pool.info.get(puuid) is not before:
                    self.dn["cands"] += 1

    def on_result(self, gkey: tuple[str, int], status: int, data: Any) -> None:
        g = self.live.get(gkey)
        if g is None:
            return
        now = self.now()
        info = data.get("info") if (status == 200 and isinstance(data, dict)) else None
        if info:
            self._finalize(g, info)
            return
        g.attempts += 1
        if now > g.deadline:
            self.n["failed"] += 1
            self.db.exec("UPDATE games SET status='failed', result_attempts=? WHERE platform=? AND game_id=?",
                         (g.attempts, g.platform, g.game_id))
            del self.live[gkey]
            pool, busy = self.pools.get(g.platform), self.busy[g.platform]
            for puuid in g.parts:
                busy.pop(puuid, None)
                if pool is not None and self.discovering and g.source != "featured":
                    pool.add_snow(puuid, now - 4 * MIN, g.tier, streak=g.streak.get(puuid, 0))
            return
        lag = self.result_src[g.region].lag_ema
        interval = RESULT_RETRY + min(10 * MIN, 2 * max(0.0, lag))
        self.schedule_result(gkey, now + interval)

    def _finalize(self, g: GameState, info: dict) -> None:
        gkey = (g.platform, g.game_id)
        parts = info.get("participants") or []
        dur = int(info.get("gameDuration") or 0)
        if dur > 20000:                      # very old matches reported milliseconds
            dur //= 1000
        start_ms = int(info.get("gameStartTimestamp") or 0)
        end_ms = int(info.get("gameEndTimestamp") or 0) or (start_ms + dur * 1000 if start_ms else
                                                           self.clock.now_ms())
        remake = dur < 300 or any(p.get("gameEndedInEarlySurrender") for p in parts)
        queue = info.get("queueId")
        status = "remake" if remake else ("done" if queue in (None, QUEUE_SOLO) else "failed")
        self.db.exec("UPDATE games SET status=?, game_duration=?, game_version=?, game_end=?, result_attempts=?, "
                     "game_start=COALESCE(game_start, ?) WHERE platform=? AND game_id=?",
                     (status, dur, info.get("gameVersion"), end_ms, g.attempts + 1, start_ms or None,
                      g.platform, g.game_id))
        for p in parts:
            puuid = p.get("puuid")
            if not puuid:
                continue
            self.db.exec("UPDATE participants SET win=?, position=? WHERE platform=? AND game_id=? AND puuid=?",
                         (1 if p.get("win") else 0, p.get("teamPosition") or "", g.platform, g.game_id, puuid))
        # Exactness guard independent of lastPlayTime semantics: a lookup made after the game ended is not trusted.
        self.db.exec("UPDATE participants SET mastery_status='stale' WHERE platform=? AND game_id=? "
                     "AND mastery_status IN ('ok','none') AND mastery_fetched_at >= ?",
                     (g.platform, g.game_id, end_ms))
        del self.live[gkey]
        busy, pool = self.busy[g.platform], self.pools[g.platform]
        end_s = end_ms / 1000.0
        for p in parts:
            puuid = p.get("puuid")
            if puuid:
                busy.pop(puuid, None)
                if self.discovering and g.source != "featured":   # featured games carry no tier: no lineage
                    pool.add_snow(puuid, end_s, g.tier, streak=g.streak.get(puuid, 0))
        if status == "done":
            ok = [st for st, at in g.mastery.values() if st in ("ok", "none") and at < end_ms]
            usable = len(ok)
            self.n["games_done"] += 1
            self.n["samples"] += usable
            self.n["first_games"] += ok.count("none")
            self.sample_events.append((self.now(), usable))
        elif status == "remake":
            self.n["remakes"] += 1
        else:
            self.n["failed"] += 1

    # ---------------------------------------------------------------- state load / persist
    def load_state(self) -> None:
        now = self.now()
        db = self.db
        self.known = {(p, g) for p, g in db.query("SELECT platform, game_id FROM games")}
        self.base_samples = db.scalar("SELECT COUNT(*) FROM samples") or 0
        self.base_done = db.scalar("SELECT COUNT(*) FROM games WHERE status='done'") or 0
        for k, h, t in db.query("SELECT key, hits, trials FROM probe_stats"):
            self.hits.d[k] = [h, t]
        fetched: dict[str, dict[str, int]] = {p: {} for p in self.platforms}
        for p, k, at in db.query("SELECT platform, key, fetched_at FROM seed_cursor"):
            if p in fetched:
                fetched[p][k] = at
        self.seed_planners = {p: SeedPlanner(fetched[p]) for p in self.platforms}
        recent = int((now - 6 * 3600) * 1000)
        self.seen_matches = {m for (m,) in db.query("SELECT match_id FROM seen_matches WHERE seen_at >= ?", (recent,))}
        resumed = 0
        stale_now = 0
        for plat, tier, cnt in db.query("SELECT platform, tier_hint, COUNT(*) FROM games "
                                        "WHERE status IN ('live','done') GROUP BY 1, 2"):
            if plat in self.tier_counts:
                tc = self.tier_counts[plat]
                tc[tier_group(tier)] = tc.get(tier_group(tier), 0) + cnt
        for (plat, gid, region, gst, disc, tier, attempts, source) in db.query(
                "SELECT platform, game_id, region, game_start, discovered_at, tier_hint, result_attempts, source "
                "FROM games WHERE status='live'"):
            if plat not in self.pools:
                continue
            start_ref = (gst or disc) / 1000.0
            parts = db.query("SELECT puuid, champion_id, mastery_status FROM participants "
                             "WHERE platform=? AND game_id=?", (plat, gid))
            g = GameState(plat, gid, region, start_ref, bool(gst), tier, {p: ch for p, ch, _ in parts},
                          attempts=attempts or 0, deadline=max(start_ref + GIVE_UP, now + 15 * MIN),
                          source=source or "probe")
            gkey = (plat, gid)
            self.live[gkey] = g
            for puuid, champ, st in parts:
                self.busy[plat][puuid] = max(start_ref + BUSY_FOR, now + 5 * MIN)
                if st is None:
                    if now - start_ref > MASTERY_MAX_LAG:
                        self.on_mastery(gkey, puuid, -2, None)
                        stale_now += 1
                    else:
                        self.mastery_q[plat].append((gkey, puuid, champ))
                else:
                    g.mastery[puuid] = (st, 0)
            self.schedule_result(gkey, max(now + 5, start_ref + FIRST_CHECK))
            resumed += 1
        ncand = 0
        for plat, puuid, tier, ref, misses, source, streak in db.query(
                "SELECT platform, puuid, tier_hint, ref_time, misses, source, streak FROM candidates"):
            pool = self.pools.get(plat)
            if pool is None or self.is_busy(plat, puuid, now):
                continue
            if ref is not None and now - ref > DELAY_EDGES_MIN[-1] * MIN:
                continue
            pool.restore(puuid, ref, misses or 0, tier, source, streak or 0)
            ncand += 1
        if resumed or ncand:
            self.log(f"resumed: {resumed} live games (results pending), {ncand} candidates, "
                     f"{stale_now} unfetched masteries marked stale; db has {self.base_done} done games / "
                     f"{self.base_samples} usable samples")

    def persist_state(self) -> None:
        db = self.db
        db.exec("DELETE FROM candidates", ())
        for plat, pool in self.pools.items():
            for c in pool.info.values():
                db.exec("INSERT OR REPLACE INTO candidates (platform, puuid, tier_hint, ref_time, misses, source, "
                        "streak) VALUES (?,?,?,?,?,?,?)", (plat, c.puuid, c.tier, c.ref, c.misses, c.source, c.streak))
        for k, (h, t) in self.hits.d.items():
            db.exec("INSERT OR REPLACE INTO probe_stats (key, hits, trials) VALUES (?,?,?)", (k, h, t))
        self.flush_request_stats()

    def flush_request_stats(self) -> None:
        counts, self.client.req_counts = self.client.req_counts, {}
        for (route, kind, status), n in counts.items():
            self.db.exec("INSERT INTO request_stats (route, kind, status, count) VALUES (?,?,?,?) "
                         "ON CONFLICT(route, kind, status) DO UPDATE SET count = count + excluded.count",
                         (route, kind, status, n))

    # ---------------------------------------------------------------- wiring / loops
    def wire(self) -> None:
        for p in self.platforms:
            r = self.client.route(p)
            r.add_source(1, MasterySource(self, p))
            r.add_source(2, FeaturedSource(self, p))
            r.add_source(3, SeedSource(self, p, self.seed_planners[p]))
            r.add_source(4, ProbeSource(self, p))
        for reg in self.regions:
            src = ResultSource(self, reg)
            self.result_src[reg] = src
            route = self.client.route(reg)
            route.add_source(1, src)                                  # result checks always first
            route.add_source(2, DiscoveryDetailSource(self, reg))     # finish discoveries already started
            route.add_source(3, DiscoveryIdsSource(self, reg))        # new seeds, only with spare budget

    def samples_per_hour(self) -> float:
        now = self.now()
        ev = self.sample_events
        while ev and ev[0][0] < now - 3600:
            ev.popleft()
        span = min(3600.0, max(60.0, now - self.started_at))
        return sum(n for _, n in ev) * 3600.0 / span

    def report(self, detail: bool = False) -> None:
        n = self.n
        now = self.now()
        mtot = n["m_ok"] + n["m_none"] + n["m_stale"]
        stale = n["m_stale"] / mtot if mtot else 0.0
        hit = n["probe_hits"] / n["probes"] if n["probes"] else 0.0
        mq = sum(len(q) for q in self.mastery_q.values())
        overdue = sum(1 for h in self.result_heap.values() for d, _, _ in h if d <= now)
        cands = sum(len(p) for p in self.pools.values())
        n429 = sum(self.client.n429.values())
        mode = "" if self.discovering else " [draining]"
        self.log(f"samples {self.base_samples + n['samples']:,} (+{n['samples']:,} run, "
                 f"{self.samples_per_hour():,.0f}/h, first-game {n['first_games']}) | games done "
                 f"{self.base_done + n['games_done']:,} live {len(self.live)} remake {n['remakes']} failed "
                 f"{n['failed']} | probes {n['probes']:,} yield {hit:.1%} | stale {stale:.1%} | queues mastery {mq} "
                 f"results {sum(len(h) for h in self.result_heap.values())} (overdue {overdue}) cands {cands:,} | "
                 f"429s {n429} exc {self.client.exceptions + self.db.errors}{mode} | {self.source_summary()}")
        if detail:
            parts = []
            for b in range(len(DELAY_EDGES_MIN) - 1):
                h = t = 0
                for k, v in self.hits.d.items():
                    if k.startswith(f"snow:{b}:"):
                        h += v[0]
                        t += v[1]
                if t:
                    parts.append(f"{DELAY_EDGES_MIN[b]}-{DELAY_EDGES_MIN[b + 1]}m {h / t:.0%}/{t}")
            for s in range(1, STREAK_CAP + 1):
                h = t = 0
                for k, v in self.hits.d.items():
                    if k.startswith("snow:") and k.endswith(f":s{s}"):
                        h += v[0]
                        t += v[1]
                if t:
                    parts.append(f"streak{s}{'+' if s == STREAK_CAP else ''} {h / t:.0%}/{t}")
            v = self.hits.d.get("seed:3")
            if v and v[1]:
                parts.append(f"fallback {v[0] / v[1]:.1%}/{v[1]}")
            sh = st = 0
            for m in range(3):
                v = self.hits.d.get(f"seed:{m}")
                if v:
                    sh += v[0]
                    st += v[1]
            if st:
                parts.append(f"seed {sh / st:.0%}/{st}")
            self.log("  probe yield by delay since last game: " + (", ".join(parts) or "-"))
            tot: dict[str, int] = {}
            for tc in self.tier_counts.values():
                for g, k in tc.items():
                    tot[g] = tot.get(g, 0) + k
            s_all = sum(tot.values()) or 1
            self.log("  tier mix of games (incl. db): " + ", ".join(
                f"{g} {tot.get(g, 0) / s_all:.0%}" for g in list(TIER_TARGET) + ["UNKNOWN"] if tot.get(g)))
            span = max(1.0, now - self.started_at)
            rates = [f"{name} {r.sent * 60 / span:.0f}/min" for name, r in sorted(self.client.routes.items())]
            lim = next(iter(self.client.routes.values())).app.describe() if self.client.routes else "-"
            self.log(f"  route req rates (per sim-minute): {', '.join(rates)} | app limit {lim}")

    def source_summary(self) -> str:
        names = {"snow": "post", "disc": "disc", "seed": "seed", "chain": "chain"}
        ys = " ".join(f"{names.get(k, k)} {h / t:.1%}/{t:,}" for k, (h, t) in sorted(self.src_stats.items()) if t)
        d = self.dn
        act = 1 - d["ids_empty"] / d["ids"] if d["ids"] else 0.0
        dq = sum(len(q) for qs in self.disc_seeds.values() for q in qs.values())
        return (f"yield by source: {ys or '-'} | discovery: ids {d['ids']:,} (active {act:.0%}, dup {d['ids_dup']}) "
                f"details {d['details']:,} fresh {d['fresh']:,} late {d['late']:,} old {d['old']:,} "
                f"+cands {d['cands']:,} seedq {dq:,}")

    async def reporter(self) -> None:
        i = 0
        while True:
            await asyncio.sleep(self.args.report_every)
            i += 1
            try:
                self.report(detail=(i % 5 == 0))
                self.flush_request_stats()
                for k, (h, t) in self.hits.d.items():
                    self.db.exec("INSERT OR REPLACE INTO probe_stats (key, hits, trials) VALUES (?,?,?)",
                                 (k, h, t))
            except Exception:
                self.client.log_exception("reporter")

    async def maintenance(self) -> None:
        while True:
            await asyncio.sleep(5)
            now = self.now()
            for busy in self.busy.values():
                if len(busy) > 5000:
                    for k in [k for k, v in busy.items() if v < now]:
                        del busy[k]

    def stop_reason(self) -> Optional[str]:
        if self.client.fatal is not None:
            return "fatal"
        if STOP_NOW_FILE.exists():
            return "stop-now"
        if STOP_FILE.exists():
            return "stop-file"
        if self.args.hours and self.now() - self.started_at >= self.args.hours * 3600:
            return "hours"
        if self.args.max_games and self.n["games_done"] >= self.args.max_games:
            return "max-games"
        return None

    async def run(self) -> str:
        self.load_state()
        self.wire()
        self.client.start()
        bg = [asyncio.create_task(self.db.flusher(1.0)), asyncio.create_task(self.reporter()),
              asyncio.create_task(self.maintenance())]
        reason = None
        try:
            while reason is None:
                await asyncio.sleep(0.5)
                reason = self.stop_reason()
            if reason in ("stop-file", "hours", "max-games"):
                if reason == "stop-file":
                    STOP_FILE.unlink(missing_ok=True)
                drain_until = self.now() + self.args.drain_minutes * MIN
                self.discovering = False
                self.log(f"stopping ({reason}): no new games; draining {len(self.live)} live games for up to "
                         f"{self.args.drain_minutes:g} min (create data/STOP_NOW to skip)")
                while self.live and self.now() < drain_until and self.client.fatal is None \
                        and not STOP_NOW_FILE.exists():
                    await asyncio.sleep(0.5)
            if STOP_NOW_FILE.exists():
                STOP_NOW_FILE.unlink(missing_ok=True)
        finally:
            for t in bg:
                t.cancel()
        return reason or "?"

    async def shutdown(self) -> None:
        await self.client.close()
        self.persist_state()
        self.db.flush_sync()
        self.report(detail=True)


# ----------------------------------------------------------------------------------------------------------------
async def make_clock(args: argparse.Namespace, session_check: bool = True) -> Clock:
    scale = getattr(args, "time_scale", None)
    if args.base_url and session_check:
        import aiohttp
        try:
            async with aiohttp.ClientSession() as s:
                async with s.get(args.base_url.rstrip("/") + "/__clock", timeout=aiohttp.ClientTimeout(total=5)) as r:
                    if r.status == 200:
                        d = await r.json()
                        return Clock(d["scale"], d["real_epoch"], d["sim_epoch"])
        except Exception:
            pass
    return Clock(scale or 1.0)


def get_key(log: Logger) -> Optional[str]:
    key = load_key(ROOT)
    if not key:
        log("No API key: set RIOT_API_KEY or create .env in the project root with RIOT_API_KEY=RGAPI-...")
    return key


async def cmd_check(args: argparse.Namespace) -> int:
    log = Logger(None)
    key = get_key(log)
    if not key:
        return 2
    clock = await make_clock(args)
    client = RiotClient(key, clock, args.base_url, logger=log)
    await client.open()
    try:
        plats = PLATFORMS if args.platforms == "all" else [p.strip().upper() for p in args.platforms.split(",")]
        ok_plat, bad_auth = [], 0

        async def one(p: str) -> tuple[str, int, int, int]:
            r = client.route(p)
            s1, _, h1 = await r.fetch_now("status", "/lol/status/v4/platform-data")
            s2, d2, _ = await r.fetch_now("featured", "/lol/spectator/v5/featured-games")
            ng = len(d2.get("gameList") or []) if isinstance(d2, dict) else -1
            return p, s1, s2, ng

        res = await asyncio.gather(*(one(p) for p in plats))
        print(f"{'platform':9} {'status':>6} {'featured':>9} featured-games (403 = not allowed for dev keys; optional)")
        for p, s1, s2, ng in res:
            print(f"{p:9} {s1:>6} {s2:>9} {ng if ng >= 0 else '-'}")
            if s1 == 200:
                ok_plat.append(p)
            if s1 in (401, 403) or s2 == 401:
                bad_auth += 1
        regions = sorted({PLATFORM_REGION[p] for p in plats})
        print(f"\n{'region':9} match-v5 (404 on a dummy id = reachable)")
        sample_plat = {PLATFORM_REGION[p]: p for p in plats}
        for reg in regions:
            s, _, _ = await client.route(reg).fetch_now("match", f"/lol/match/v5/matches/{sample_plat[reg]}_1")
            print(f"{reg:9} {s}")
            if s in (401, 403):
                bad_auth += 1
        # assumption checks on the first working platform (a handful of requests)
        if ok_plat:
            p0 = ok_plat[0]
            r0 = client.route(p0)
            print(f"\nassumption checks on {p0}:")
            _, d_f, _ = await r0.fetch_now("featured", "/lol/spectator/v5/featured-games")
            games = (d_f.get("gameList") or []) if isinstance(d_f, dict) else []
            if games:
                fp = games[0].get("participants") or []
                print(f"  featured participants carry puuid: {bool(fp) and all(bool(x.get('puuid')) for x in fp)}"
                      f" | queues: {sorted({g.get('gameQueueConfigId') for g in games})}")
            s_l, d_l, _ = await r0.fetch_now("league", "/lol/league/v4/entries/RANKED_SOLO_5x5/GOLD/II?page=1")
            entries = d_l if isinstance(d_l, list) else []
            has_puuid = bool(entries) and all(bool(e.get("puuid")) for e in entries)
            print(f"  league entries: HTTP {s_l}, {len(entries)} entries, all carry puuid: {has_puuid}")
            if entries and entries[0].get("puuid"):
                pu = entries[0]["puuid"]
                s_s, _, _ = await r0.fetch_now("spectator", f"/lol/spectator/v5/active-games/by-summoner/{pu}")
                print(f"  spectator by-puuid: HTTP {s_s} (200 = in game, 404 = not in game)")
                seen = []
                for champ in (1, 266, 103):
                    s_m, d_m, _ = await r0.fetch_now(
                        "mastery", f"/lol/champion-mastery/v4/champion-masteries/by-puuid/{pu}/by-champion/{champ}")
                    keys = ",".join(sorted(d_m)) if isinstance(d_m, dict) else ""
                    seen.append(f"champ {champ}: HTTP {s_m} {keys}")
                print("  mastery by-champion: " + " | ".join(seen))
                reg0 = client.route(PLATFORM_REGION[p0])
                s_i, d_i, _ = await reg0.fetch_now(
                    "matchids", f"/lol/match/v5/matches/by-puuid/{pu}/ids?queue=420&count=1&startTime="
                                f"{int(clock.now()) - 3 * 3600}")
                print(f"  match-ids (ranked, last 3h, count=1): HTTP {s_i} -> {d_i}")
        any_route = next(iter(client.routes.values()))
        print(f"\nlearned app limit: {any_route.app.describe()}")
        meth = {}
        for r in client.routes.values():
            for m, lim in r.methods.items():
                meth[m] = lim.describe()
        for m, d in sorted(meth.items()):
            print(f"method limit {m:9}: {d}")
        print(f"\nusable platforms ({len(ok_plat)}): {','.join(ok_plat)}")
        if bad_auth:
            print(f"\n{KEY_INVALID_MSG}")
            return 3
        return 0 if ok_plat else 1
    finally:
        await client.close()


async def cmd_run(args: argparse.Namespace) -> int:
    log = Logger(Path(args.log))
    key = get_key(log)
    if not key:
        return 2
    clock = await make_clock(args)
    db = Database(Path(args.db), logger=log)
    client = RiotClient(key, clock, args.base_url, max_inflight=args.max_inflight, logger=log)
    await client.open()
    wanted = DEFAULT_PLATFORMS if args.platforms == "all" else [p.strip().upper() for p in args.platforms.split(",")]
    if args.platforms == "all":
        log(f"skipping {', '.join(sorted(SPECTATOR_HIDDEN))}: spectator hides ranked games there")
    unknown = [p for p in wanted if p not in PLATFORM_REGION]
    if unknown:
        log(f"unknown platforms: {unknown}")
        await client.close()
        return 2
    # quick availability probe (1 request per platform)
    res = await asyncio.gather(*(client.route(p).fetch_now("status", "/lol/status/v4/platform-data")
                                 for p in wanted))
    if any(s in (401, 403) for s, _, _ in res):
        log(f"FATAL: {KEY_INVALID_MSG}")
        await client.close()
        db.close()
        return 3
    platforms = [p for p, (s, _, _) in zip(wanted, res) if s == 200]
    dropped = [p for p in wanted if p not in platforms]
    if dropped:
        log(f"dropping unreachable platforms: {', '.join(dropped)}")
    if not platforms:
        log("no reachable platforms")
        await client.close()
        db.close()
        return 1
    if clock.scale != 1:
        log(f"(test mode: time scale x{clock.scale:g})")
    log(f"crawl start: {len(platforms)} platforms ({','.join(platforms)}), db={args.db}, hours={args.hours or 'unlimited'}")
    crawler = Crawler(args, client, db, clock, log, platforms)
    reason = "interrupted"
    try:
        reason = await crawler.run()
    except (asyncio.CancelledError, KeyboardInterrupt):
        log("interrupted — saving state")
    finally:
        await crawler.shutdown()
        db.close()
    log(f"crawl stopped ({reason}). Run `crawl.py run` again to resume.")
    if isinstance(client.fatal, KeyInvalid):
        return 3
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    path = Path(args.db)
    if not path.exists():
        print(f"no database at {path}")
        return 1
    con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=30)
    q = lambda s, p=(): con.execute(s, p).fetchall()  # noqa: E731
    st = dict(q("SELECT status, COUNT(*) FROM games GROUP BY status"))
    print(f"games: live {st.get('live', 0):,}  done {st.get('done', 0):,}  remake {st.get('remake', 0):,}  "
          f"failed {st.get('failed', 0):,}")
    usable = q("SELECT COUNT(*), SUM(mastery_points = 0), SUM(win) FROM samples")[0]
    print(f"usable samples: {usable[0]:,}  (first-game samples: {usable[1] or 0:,}; win share "
          f"{(usable[2] or 0) / usable[0]:.3f})" if usable[0] else "usable samples: 0")
    ms = dict(q("SELECT COALESCE(mastery_status,'pending'), COUNT(*) FROM participants GROUP BY 1"))
    tot = sum(ms.get(k, 0) for k in ("ok", "none", "stale"))
    print("mastery status: " + "  ".join(f"{k} {v:,}" for k, v in sorted(ms.items())) +
          (f"  -> stale rate {ms.get('stale', 0) / tot:.2%}" if tot else ""))
    ref = q("SELECT MAX(discovered_at) FROM games")[0][0] or int(time.time() * 1000)
    lh = q("SELECT COUNT(DISTINCT s.platform || s.game_id), COUNT(*) FROM samples s JOIN games g "
           "USING (platform, game_id) WHERE g.game_end >= ?", (ref - 3600_000,))[0]
    print(f"last hour (before newest discovery): {lh[0]:,} games, {lh[1]:,} usable samples")
    print("\nper platform (done games / usable samples):")
    rows = q("SELECT g.platform, COUNT(DISTINCT g.game_id), "
             "(SELECT COUNT(*) FROM samples s WHERE s.platform = g.platform) FROM games g WHERE g.status='done' "
             "GROUP BY g.platform ORDER BY 2 DESC")
    for p, gdone, smp in rows:
        print(f"  {p:6} {gdone:>8,} {smp:>10,}")
    tiers = q("SELECT COALESCE(tier_hint,'UNKNOWN'), COUNT(*) FROM games WHERE status='done' GROUP BY 1 "
              "ORDER BY 2 DESC")
    if tiers:
        print("tier hints: " + ", ".join(f"{t} {n:,}" for t, n in tiers))
    src = q("SELECT COALESCE(source,'?'), COUNT(*) FROM games GROUP BY 1")
    if src:
        print("game source: " + ", ".join(f"{s} {n:,}" for s, n in src))
    gaps = q("SELECT g.game_start - p.mastery_last_play FROM participants p JOIN games g USING (platform, game_id) "
             "WHERE p.mastery_status='ok' AND g.game_start IS NOT NULL AND p.mastery_last_play IS NOT NULL "
             "ORDER BY RANDOM() LIMIT 20000")
    if gaps:
        edges = [(0, "<0"), (5 * 60e3, "0-5m"), (15 * 60e3, "5-15m"), (60 * 60e3, "15-60m"),
                 (24 * 3600e3, "1-24h"), (float("inf"), ">1d")]
        cnt = {lab: 0 for _, lab in edges}
        for (gap,) in gaps:
            for e, lab in edges:
                if gap < e:
                    cnt[lab] += 1
                    break
        print("gap game_start - lastPlayTime (ok rows): " + ", ".join(f"{k} {v}" for k, v in cnt.items()))
    req = q("SELECT kind, status, SUM(count) FROM request_stats GROUP BY kind, status ORDER BY kind, status")
    if req:
        print("\nrequests by kind/status:")
        cur = None
        line = ""
        for kind, status, n in req:
            if kind != cur:
                if line:
                    print(line)
                cur, line = kind, f"  {kind:9}"
            line += f"  {status}:{n:,}"
        print(line)
        tot = q("SELECT SUM(count) FROM request_stats")[0][0]
        print(f"  total requests: {tot:,}")
    con.close()
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Mastery Curve live-game crawler")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="verify key, platforms and rate limits")
    c.add_argument("--platforms", default="all")
    c.add_argument("--base-url", default=None, help=argparse.SUPPRESS)
    c.add_argument("--time-scale", type=float, default=None, help=argparse.SUPPRESS)
    r = sub.add_parser("run", help="crawl")
    r.add_argument("--platforms", default="all", help="all | comma list, e.g. EUW1,NA1,KR")
    r.add_argument("--hours", type=float, default=0, help="stop discovering after H hours (0 = until stopped)")
    r.add_argument("--max-games", type=int, default=0, help="stop after N finished games this run (0 = no limit)")
    r.add_argument("--db", default=str(DEFAULT_DB))
    r.add_argument("--log", default=str(LOG_PATH), help="progress log file")
    r.add_argument("--drain-minutes", type=float, default=35,
                   help="after --hours/--max-games/STOP: keep resolving live games this long")
    r.add_argument("--report-every", type=float, default=60, help="progress line interval (real seconds)")
    r.add_argument("--max-inflight", type=int, default=12)
    r.add_argument("--no-featured", action="store_true", help="do not poll featured games")
    r.add_argument("--no-discovery", action="store_true",
                   help="disable active-session discovery on the regional routes (A/B testing)")
    r.add_argument("--no-tier-balance", action="store_true",
                   help="do not steer probes/seeding toward the ranked tier mix (more games/hour, elo mix drifts)")
    r.add_argument("--stale-margin-min", type=float, default=0.0,
                   help="treat lastPlayTime >= game start minus this many minutes as stale")
    r.add_argument("--base-url", default=None, help="override API base (mock server)")
    r.add_argument("--time-scale", type=float, default=None, help=argparse.SUPPRESS)
    s = sub.add_parser("stats", help="print dataset totals")
    s.add_argument("--db", default=str(DEFAULT_DB))
    args = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass
    if args.cmd == "stats":
        return cmd_stats(args)
    try:
        return asyncio.run(cmd_check(args) if args.cmd == "check" else cmd_run(args))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
