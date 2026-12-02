"""Local mock of the Riot endpoints the crawler uses, with a simulated player population that chains games.

  .venv/Scripts/python crawler/mock_riot.py --port 8089 --scale 20 --players 4000 --platforms EUW1,NA1,KR

Everything (game clock *and* rate-limit windows) runs in simulated time = real time × scale, so a crawl against
the mock at --scale 20 shows in 3 real minutes what a dev key does in one hour. The crawler syncs its clock from
GET /__clock. URL layout: http://127.0.0.1:PORT/{route}/lol/... (route = euw1, europe, ...). Key: RGAPI-mock.
"""
from __future__ import annotations

import argparse
import heapq
import itertools
import math
import random
import time
from collections import defaultdict, deque
from typing import Optional

from aiohttp import web

KEY = "RGAPI-mock"
PLATFORM_REGION = {
    "NA1": "americas", "BR1": "americas", "LA1": "americas", "LA2": "americas",
    "EUW1": "europe", "EUN1": "europe", "TR1": "europe", "RU": "europe", "ME1": "europe",
    "KR": "asia", "JP1": "asia", "OC1": "sea", "SG2": "sea", "TW2": "sea", "VN2": "sea",
}
CHAMPS = [266, 103, 84, 166, 12, 32, 34, 1, 523, 22, 136, 268, 432, 200, 53, 63, 201, 233, 51, 164, 69, 31, 42, 122,
          131, 119, 36, 245, 60, 28, 81, 9, 114, 105, 3, 41, 86, 150, 79, 104, 887, 120, 74, 910, 420, 39, 427, 40,
          59, 24, 126, 202, 222, 145, 429, 43, 30, 38, 55, 10, 141, 85, 121, 203, 240, 96, 897, 7, 64, 89, 876, 127,
          236, 117, 99, 54, 90, 57, 11, 902, 21, 62, 82, 25, 950, 267, 75, 111, 518, 76, 895, 56, 20, 2, 61, 516, 80,
          78, 555, 246, 133, 497, 33, 421, 526, 888, 58, 107, 92, 68, 13, 360, 113, 235, 147, 875, 35, 98, 102, 27,
          14, 15, 72, 901, 37, 16, 50, 517, 134, 223, 163, 91, 44, 17, 412, 18, 48, 23, 4, 29, 77, 6, 110, 67, 45,
          161, 711, 254, 234, 112, 8, 106, 19, 498, 101, 5, 157, 777, 83, 350, 154, 238, 221, 115, 26, 142, 143, 799,
          800, 893]
TIERS = ["IRON", "BRONZE", "SILVER", "GOLD", "PLATINUM", "EMERALD", "DIAMOND", "MASTER", "GRANDMASTER", "CHALLENGER"]
TIER_W = [0.06, 0.16, 0.20, 0.20, 0.16, 0.13, 0.07, 0.015, 0.003, 0.0012]
DIVS = ["I", "II", "III", "IV"]
POSITIONS = ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"]
APP_LIMITS = [(20, 1.0), (100, 120.0)]
METHOD_LIMITS = {"status": [(20000, 10.0)], "featured": [(20000, 10.0)], "spectator": [(20000, 10.0)],
                 "mastery": [(20000, 10.0)], "league": [(50, 10.0)], "apex": [(30, 10.0), (500, 600.0)],
                 "match": [(2000, 10.0)], "matchids": [(2000, 10.0)]}


class SimClock:
    def __init__(self, scale: float):
        self.scale = scale
        self.real_epoch = time.time()
        self.sim_epoch = self.real_epoch

    def now(self) -> float:
        return self.sim_epoch + (time.time() - self.real_epoch) * self.scale


class Player:
    __slots__ = ("puuid", "tier", "div", "mastery", "state", "game", "queued_at", "pool", "weights", "act",
                 "history")

    def __init__(self, puuid: str, tier: str, div: str):
        self.puuid, self.tier, self.div = puuid, tier, div
        self.mastery: dict[int, list] = {}
        self.state = "off"
        self.game: Optional[int] = None
        self.queued_at = 0.0
        self.pool: list[int] = []
        self.weights: list[float] = []
        self.act = 1.0                       # activity multiplier (more games, shorter offline gaps)
        self.history: list[tuple[float, int, int]] = []   # (start, game id, queue) of finished games, newest last


class Game:
    __slots__ = ("gid", "queue", "start", "end", "dur", "parts", "winner", "remake", "bans")


class PlatformSim:
    def __init__(self, platform: str, n: int, clock: SimClock, rng: random.Random, offline_hours: float = 4.0):
        self.platform, self.clock, self.rng = platform, clock, rng
        self.offline_hours = offline_hours
        self.players: dict[str, Player] = {}
        self.by_div: dict[tuple[str, str], list[str]] = defaultdict(list)
        self.events: list = []
        self.seq = itertools.count()
        self.queue: list[str] = []
        self.live: dict[int, Game] = {}
        self.matches: dict[int, Game] = {}
        self.finished_order: deque[tuple[float, int]] = deque()
        self.next_gid = rng.randint(7_000_000_000, 7_100_000_000)
        t0 = clock.now() - 3 * 3600
        self.last_tick = t0
        now_ms = clock.now() * 1000
        for i in range(n):
            tier = rng.choices(TIERS, TIER_W)[0]
            div = "I" if tier in ("MASTER", "GRANDMASTER", "CHALLENGER") else rng.choice(DIVS)
            p = Player(f"{platform.lower()}-p{i:06d}-" + "".join(rng.choice("abcdef0123456789") for _ in range(40)),
                       tier, div)
            k = rng.randint(3, 12)
            pool = rng.sample(CHAMPS, k)
            for j, ch in enumerate(pool):
                med = 140_000 if j == 0 else 18_000
                pts = int(math.exp(rng.gauss(math.log(med), 1.2)))
                p.mastery[ch] = [pts, 1 + pts // 11000, int(now_ms - rng.uniform(1, 60) * 86400_000)]
            p.pool = pool
            p.weights = [math.sqrt(p.mastery[c][0]) for c in pool]
            p.act = math.exp(rng.gauss(0, 0.8))
            self.players[p.puuid] = p
            self.by_div[(tier, div)].append(p.puuid)
            self._push(t0 + rng.expovariate(p.act / (offline_hours * 3600)), "login", p.puuid)
        self.advance(clock.now())

    def _push(self, t: float, kind: str, data) -> None:
        heapq.heappush(self.events, (t, next(self.seq), kind, data))

    def advance(self, t: float) -> None:
        while True:
            next_tick = self.last_tick + 20.0
            next_ev = self.events[0][0] if self.events else math.inf
            if min(next_tick, next_ev) > t:
                break
            if next_ev <= next_tick:
                et, _, kind, data = heapq.heappop(self.events)
                if kind == "login":
                    p = self.players[data]
                    p.state, p.queued_at = "queue", et
                    self.queue.append(data)
                elif kind == "end":
                    self._end(data, et)
            else:
                self.last_tick = next_tick
                self._form(next_tick)
        while self.finished_order and self.finished_order[0][0] < t - 4 * 3600:
            _, gid = self.finished_order.popleft()
            self.matches.pop(gid, None)

    def _form(self, t: float) -> None:
        ready = [pid for pid in self.queue if self.players[pid].queued_at <= t - 45]
        if len(ready) < 10:
            return
        waiting = [pid for pid in self.queue if self.players[pid].queued_at > t - 45]
        ready.sort(key=lambda pid: (TIERS.index(self.players[pid].tier), self.rng.random()))
        full = len(ready) // 10 * 10
        for i in range(0, full, 10):
            self._new_game(ready[i:i + 10], t)
        self.queue = ready[full:] + waiting

    def _new_game(self, pids: list[str], t: float) -> None:
        rng = self.rng
        g = Game()
        g.gid = self.next_gid
        self.next_gid += rng.randint(1, 40)
        g.queue = rng.choices([420, 440, 400], [0.86, 0.08, 0.06])[0]
        g.start = t + 90.0
        g.remake = rng.random() < 0.02
        g.dur = 190 if g.remake else int(min(3000, max(900, rng.gauss(1750, 380))))
        g.end = g.start + g.dur
        used: set[int] = set()
        parts = []
        for i, pid in enumerate(pids):
            p = self.players[pid]
            ch = None
            if rng.random() < 0.93:
                for _ in range(4):
                    c = rng.choices(p.pool, p.weights)[0]
                    if c not in used:
                        ch = c
                        break
            while ch is None or ch in used:
                ch = rng.choice(CHAMPS)
            used.add(ch)
            parts.append({"puuid": pid, "championId": ch, "teamId": 100 if i < 5 else 200,
                          "teamPosition": POSITIONS[i % 5]})
            p.state, p.game = "game", g.gid
        g.parts = parts
        avail = [c for c in CHAMPS if c not in used]
        g.bans = [{"championId": rng.choice(avail) if rng.random() > 0.05 else -1,
                   "teamId": 100 if k < 5 else 200, "pickTurn": k + 1} for k in range(10)]
        s = 0.0
        for prt in parts:
            m = self.players[prt["puuid"]].mastery.get(prt["championId"], [0])[0]
            s += (0.25 if prt["teamId"] == 100 else -0.25) * (math.log10(m + 1000) - 4.5)
        g.winner = 100 if rng.random() < 1 / (1 + math.exp(-s)) else 200
        self.live[g.gid] = g
        self._push(g.end, "end", g.gid)

    def _end(self, gid: int, t: float) -> None:
        g = self.live.pop(gid, None)
        if g is None:
            return
        rng = self.rng
        end_ms = int(t * 1000)
        for prt in g.parts:
            p = self.players[prt["puuid"]]
            if not g.remake:
                win = prt["teamId"] == g.winner
                m = p.mastery.setdefault(prt["championId"], [0, 0, 0])
                m[0] += rng.randint(900, 1300) if win else rng.randint(450, 750)
                m[1] = 1 + m[0] // 11000
                m[2] = end_ms
            p.state, p.game = "off", None
            p.history.append((g.start, gid, g.queue))
            if len(p.history) > 20:
                del p.history[0]
            if rng.random() < 0.65:
                self._push(t + rng.uniform(60, 240), "login", p.puuid)
            else:
                self._push(t + rng.expovariate(p.act / (self.offline_hours * 3600)), "login", p.puuid)
        self.matches[gid] = g
        self.finished_order.append((t, gid))

    # ---- API views
    def game_json(self, g: Game, now: float) -> dict:
        loading = now - g.start < 60
        return {
            "gameId": g.gid, "mapId": 11, "gameMode": "CLASSIC", "gameType": "MATCHED_GAME",
            "gameQueueConfigId": g.queue, "platformId": self.platform,
            "gameStartTime": 0 if loading else int(g.start * 1000),
            "gameLength": 0 if loading else int(now - g.start),
            "bannedChampions": g.bans, "observers": {"encryptionKey": "x"},
            "participants": [{"puuid": p["puuid"], "teamId": p["teamId"], "championId": p["championId"],
                              "spell1Id": 4, "spell2Id": 14, "bot": False, "profileIconId": 1,
                              "riotId": f"P{p['puuid'][-6:]}#{self.platform}"} for p in g.parts],
        }

    def spectate(self, puuid: str, now: float) -> Optional[dict]:
        p = self.players.get(puuid)
        if p is None or p.state != "game" or p.game is None:
            return None
        g = self.live.get(p.game)
        if g is None or not (g.start <= now < g.end):
            return None
        return self.game_json(g, now)

    def match_json(self, gid: int, now: float) -> Optional[dict]:
        g = self.matches.get(gid)
        if g is None or now < g.end + 45:
            return None
        return {"metadata": {"dataVersion": "2", "matchId": f"{self.platform}_{gid}",
                             "participants": [p["puuid"] for p in g.parts]},
                "info": {"gameId": gid, "platformId": self.platform, "queueId": g.queue,
                         "gameCreation": int((g.start - 90) * 1000), "gameStartTimestamp": int(g.start * 1000),
                         "gameEndTimestamp": int(g.end * 1000), "gameDuration": g.dur,
                         "gameVersion": "16.23.734.1234", "gameMode": "CLASSIC",
                         "participants": [{"puuid": p["puuid"], "championId": p["championId"],
                                           "teamId": p["teamId"], "win": p["teamId"] == g.winner,
                                           "teamPosition": p["teamPosition"],
                                           "gameEndedInEarlySurrender": g.remake} for p in g.parts]}}


class Limits:
    def __init__(self) -> None:
        self.app: dict[str, list[deque]] = {}
        self.meth: dict[tuple[str, str], list[deque]] = {}

    @staticmethod
    def _check(windows: list[deque], limits: list[tuple[int, float]], now: float) -> tuple[bool, float, list[int]]:
        counts, retry = [], 0.0
        for dq, (lim, span) in zip(windows, limits):
            while dq and dq[0] <= now - span:
                dq.popleft()
            counts.append(len(dq))
            if len(dq) >= lim:
                retry = max(retry, dq[0] + span - now)
        return retry == 0.0, retry, counts

    def hit(self, route: str, method: str, now: float):
        aw = self.app.setdefault(route, [deque() for _ in APP_LIMITS])
        ml = METHOD_LIMITS[method]
        mw = self.meth.setdefault((route, method), [deque() for _ in ml])
        ok_a, ra, ca = self._check(aw, APP_LIMITS, now)
        ok_m, rm, cm = self._check(mw, ml, now)
        if ok_a and ok_m:
            for dq in aw:
                dq.append(now)
            for dq in mw:
                dq.append(now)
            ca = [c + 1 for c in ca]
            cm = [c + 1 for c in cm]
        hdr = {"X-App-Rate-Limit": ",".join(f"{l}:{int(s)}" for l, s in APP_LIMITS),
               "X-App-Rate-Limit-Count": ",".join(f"{c}:{int(s)}" for c, (_, s) in zip(ca, APP_LIMITS)),
               "X-Method-Rate-Limit": ",".join(f"{l}:{int(s)}" for l, s in ml),
               "X-Method-Rate-Limit-Count": ",".join(f"{c}:{int(s)}" for c, (_, s) in zip(cm, ml))}
        if not ok_a:
            return False, "application", math.ceil(ra), hdr
        if not ok_m:
            return False, "method", math.ceil(rm), hdr
        return True, "", 0, hdr


def classify(path: str) -> str:
    if "/by-puuid/" in path and "/match/" in path:
        return "matchids"
    if "/status/" in path:
        return "status"
    if "featured-games" in path:
        return "featured"
    if "/spectator/" in path:
        return "spectator"
    if "champion-mastery" in path:
        return "mastery"
    if "leagues/by-queue" in path:
        return "apex"
    if "/league/" in path:
        return "league"
    if "/match/" in path:
        return "match"
    return "status"


def build_app(args: argparse.Namespace) -> web.Application:
    clock = SimClock(args.scale)
    rng = random.Random(args.seed)
    sims = {p: PlatformSim(p, args.players, clock, rng, args.offline_hours) for p in args.platforms.split(",")}
    limits = Limits()
    stats: dict[str, int] = defaultdict(int)

    def jr(data, status=200, headers=None):
        return web.json_response(data, status=status, headers=headers)

    def not_found(headers):
        return jr({"status": {"message": "Data not found", "status_code": 404}}, 404, headers)

    @web.middleware
    async def mw(request: web.Request, handler):
        path = request.path
        if path.startswith("/__"):
            return await handler(request)
        stats["requests"] += 1
        if request.headers.get("X-Riot-Token") != KEY:
            stats["403"] += 1
            return jr({"status": {"message": "Forbidden", "status_code": 403}}, 403)
        route = path.split("/")[1].upper()
        method = classify(path)
        now = clock.now()
        ok, typ, retry, hdr = limits.hit(route, method, now)
        if not ok:
            stats[f"429_{typ}"] += 1
            hdr.update({"Retry-After": str(retry), "X-Rate-Limit-Type": typ})
            return jr({"status": {"message": "Rate limit exceeded", "status_code": 429}}, 429, hdr)
        r = rng.random()
        if r < args.fault_rate:
            stats["500"] += 1
            return jr({"status": {"message": "Internal error", "status_code": 500}}, 500, hdr)
        if r < args.fault_rate + args.service_429_rate:
            stats["429_service"] += 1
            hdr["X-Rate-Limit-Type"] = "service"
            return jr({"status": {"message": "Rate limit exceeded", "status_code": 429}}, 429, hdr)
        for s in sims.values():
            s.advance(now)
        request["hdr"] = hdr
        request["now"] = now
        stats[f"ok_{method}"] += 1
        return await handler(request)

    def sim_for(request) -> Optional[PlatformSim]:
        return sims.get(request.match_info["route"].upper())

    async def h_status(request):
        r = request.match_info["route"].upper()
        if r not in PLATFORM_REGION:
            return not_found(request["hdr"])
        return jr({"id": r, "name": r, "locales": ["en_US"], "maintenances": [], "incidents": []},
                  headers=request["hdr"])

    async def h_featured(request):
        if args.featured_403:
            return jr({"status": {"message": "Forbidden", "status_code": 403}}, 403, request["hdr"])
        s = sim_for(request)
        now = request["now"]
        games = []
        if s is not None:
            cand = [g for g in s.live.values() if g.start <= now < g.end]
            for g in rng.sample(cand, min(5, len(cand))):
                games.append(s.game_json(g, now))
        return jr({"gameList": games, "clientRefreshInterval": 300}, headers=request["hdr"])

    async def h_spectator(request):
        s = sim_for(request)
        d = s.spectate(request.match_info["puuid"], request["now"]) if s else None
        if d is None:
            stats["spectator_404"] += 1
            return not_found(request["hdr"])
        stats["spectator_200"] += 1
        return jr(d, headers=request["hdr"])

    async def h_mastery(request):
        s = sim_for(request)
        p = s.players.get(request.match_info["puuid"]) if s else None
        ch = int(request.match_info["champ"])
        if p is None or ch not in p.mastery:
            return not_found(request["hdr"])
        pts, lvl, last = p.mastery[ch]
        return jr({"puuid": p.puuid, "championId": ch, "championLevel": lvl, "championPoints": pts,
                   "lastPlayTime": last, "championPointsSinceLastLevel": pts % 11000,
                   "championPointsUntilNextLevel": 11000 - pts % 11000, "tokensEarned": 0},
                  headers=request["hdr"])

    async def h_entries(request):
        s = sim_for(request)
        tier, div = request.match_info["tier"], request.match_info["div"]
        page = int(request.query.get("page", "1"))
        out = []
        if s is not None:
            ids = sorted(s.by_div.get((tier, div), []))
            for pid in ids[(page - 1) * 205: page * 205]:
                out.append({"leagueId": "x", "queueType": "RANKED_SOLO_5x5", "tier": tier, "rank": div,
                            "puuid": pid, "leaguePoints": rng.randint(0, 99),
                            "wins": int(25 * s.players[pid].act) + rng.randint(0, 10),
                            "losses": int(24 * s.players[pid].act) + rng.randint(0, 10),
                            "veteran": False, "inactive": rng.random() < 0.01, "freshBlood": False,
                            "hotStreak": False})
        return jr(out, headers=request["hdr"])

    async def h_apex(request):
        s = sim_for(request)
        tier = {"challengerleagues": "CHALLENGER", "grandmasterleagues": "GRANDMASTER",
                "masterleagues": "MASTER"}.get(request.match_info["apex"])
        if tier is None:
            return not_found(request["hdr"])
        entries = []
        if s is not None:
            for pid in s.by_div.get((tier, "I"), []):
                entries.append({"puuid": pid, "leaguePoints": rng.randint(0, 900), "rank": "I", "wins": 200,
                                "losses": 180, "veteran": True, "inactive": False, "freshBlood": False,
                                "hotStreak": False})
        return jr({"tier": tier, "leagueId": "x", "queue": "RANKED_SOLO_5x5", "name": "Mock", "entries": entries},
                  headers=request["hdr"])

    async def h_match(request):
        mid = request.match_info["mid"]
        plat, _, gid = mid.partition("_")
        s = sims.get(plat)
        if s is None or PLATFORM_REGION.get(plat) != request.match_info["route"].lower() or not gid.isdigit():
            return not_found(request["hdr"])
        d = s.match_json(int(gid), request["now"])
        if d is None:
            stats["match_404"] += 1
            return not_found(request["hdr"])
        stats["match_200"] += 1
        return jr(d, headers=request["hdr"])

    async def h_match_ids(request):
        puuid = request.match_info["puuid"]
        region = request.match_info["route"].lower()
        now = request["now"]
        plat = puuid.split("-", 1)[0].upper()
        s = sims.get(plat)
        if s is None or PLATFORM_REGION.get(plat) != region or puuid not in s.players:
            return jr([], headers=request["hdr"])
        q = request.query.get("queue")
        start = float(request.query.get("startTime", "0"))
        count = int(request.query.get("count", "20"))
        out = []
        for gstart, gid, queue in reversed(s.players[puuid].history):
            g = s.matches.get(gid)
            if g is None or now < g.end + 45 or gstart < start or (q and int(q) != queue):
                continue
            out.append(f"{plat}_{gid}")
            if len(out) >= count:
                break
        stats["matchids_nonempty" if out else "matchids_empty"] += 1
        return jr(out, headers=request["hdr"])

    async def h_clock(request):
        return jr({"real_epoch": clock.real_epoch, "sim_epoch": clock.sim_epoch, "scale": clock.scale})

    async def h_stats(request):
        live = {p: len(s.live) for p, s in sims.items()}
        return jr({"stats": dict(stats), "live_games": live, "sim_now": clock.now()})

    app = web.Application(middlewares=[mw])
    app.router.add_get("/__clock", h_clock)
    app.router.add_get("/__stats", h_stats)
    app.router.add_get("/{route}/lol/status/v4/platform-data", h_status)
    app.router.add_get("/{route}/lol/spectator/v5/featured-games", h_featured)
    app.router.add_get("/{route}/lol/spectator/v5/active-games/by-summoner/{puuid}", h_spectator)
    app.router.add_get("/{route}/lol/champion-mastery/v4/champion-masteries/by-puuid/{puuid}/by-champion/{champ}",
                       h_mastery)
    app.router.add_get("/{route}/lol/league/v4/entries/RANKED_SOLO_5x5/{tier}/{div}", h_entries)
    app.router.add_get("/{route}/lol/league/v4/{apex}/by-queue/RANKED_SOLO_5x5", h_apex)
    app.router.add_get("/{route}/lol/match/v5/matches/by-puuid/{puuid}/ids", h_match_ids)
    app.router.add_get("/{route}/lol/match/v5/matches/{mid}", h_match)
    return app


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8089)
    ap.add_argument("--scale", type=float, default=20.0)
    ap.add_argument("--players", type=int, default=4000)
    ap.add_argument("--platforms", default="EUW1,NA1,KR")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--fault-rate", type=float, default=0.005)
    ap.add_argument("--service-429-rate", type=float, default=0.002)
    ap.add_argument("--offline-hours", type=float, default=4.0, help="mean offline gap (divided by activity)")
    ap.add_argument("--featured-403", action="store_true", help="answer featured-games with 403 like a dev key")
    args = ap.parse_args()
    t = time.time()
    app = build_app(args)
    print(f"mock ready in {time.time() - t:.1f}s on :{args.port} (scale x{args.scale:g})", flush=True)
    web.run_app(app, host="127.0.0.1", port=args.port, print=None, access_log=None)


if __name__ == "__main__":
    main()
