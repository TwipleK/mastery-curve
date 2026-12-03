"""Async Riot API client: per-route sliding-window rate limiting + a pull-based priority dispatcher.

Every routing value (platform like EUW1, region like europe) is a `Route`. A route owns
  * an app-level limiter (starts at dev-key defaults, adapts to X-App-Rate-Limit headers),
  * per-method limiters (learned from X-Method-Rate-Limit headers),
  * a list of job *sources* in priority order. Whenever the limiter has a free slot the dispatcher asks the
    sources (highest priority first) for their next job. Sources decide at dispatch time what is most useful,
    so nothing goes stale while waiting in a queue.

The API key is only ever placed in the request header; it is never printed or logged.
"""
from __future__ import annotations

import asyncio
import heapq
import itertools
import os
import random
import time
import traceback
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional, Protocol

import aiohttp

PLATFORM_REGION: dict[str, str] = {
    "NA1": "americas", "BR1": "americas", "LA1": "americas", "LA2": "americas",
    "EUW1": "europe", "EUN1": "europe", "TR1": "europe", "RU": "europe", "ME1": "europe",
    "KR": "asia", "JP1": "asia",
    "OC1": "sea", "SG2": "sea", "TW2": "sea", "VN2": "sea",
}
PLATFORMS = list(PLATFORM_REGION)
# Spectator-v5 on these platforms never shows ranked games (only customs / other modes), so live sampling yields
# nothing there: 7,300 in-game hits on TW2+VN2 produced 0 Ranked Solo games. "--platforms all" skips them.
SPECTATOR_HIDDEN = {"TW2", "VN2"}
DEFAULT_PLATFORMS = [p for p in PLATFORMS if p not in SPECTATOR_HIDDEN]
REGIONS = sorted(set(PLATFORM_REGION.values()))

DEV_APP_LIMITS: list[tuple[int, float]] = [(20, 1.0), (100, 120.0)]
SAFETY = 0.92          # short windows (e.g. 20/1s) - bursts, never the throughput limit
SAFETY_LONG = 0.97     # long windows (100/120s) - the real limit; accounting is already conservative (see Window)
MAX_RETRIES = 4
MAX_429_RETRIES = 8

KEY_INVALID_MSG = ("API key expired or invalid - put a fresh key in .env (RIOT_API_KEY=RGAPI-...) and rerun; "
                   "progress is kept.")


class KeyInvalid(Exception):
    pass


# ----------------------------------------------------------------------------------------------------------------
# clock (scale > 1 only for accelerated tests against the mock server)
# ----------------------------------------------------------------------------------------------------------------
class Clock:
    def __init__(self, scale: float = 1.0, real_epoch: Optional[float] = None, sim_epoch: Optional[float] = None):
        self.scale = float(scale)
        self.real_epoch = time.time() if real_epoch is None else real_epoch
        self.sim_epoch = self.real_epoch if sim_epoch is None else sim_epoch

    def now(self) -> float:
        return self.sim_epoch + (time.time() - self.real_epoch) * self.scale

    def now_ms(self) -> int:
        return int(self.now() * 1000)

    def to_real(self, sim_seconds: float) -> float:
        return max(0.0, sim_seconds / self.scale)

    async def sleep(self, sim_seconds: float) -> None:
        await asyncio.sleep(self.to_real(sim_seconds))


# ----------------------------------------------------------------------------------------------------------------
# rate limiting
# ----------------------------------------------------------------------------------------------------------------
def parse_limits(header: Optional[str]) -> list[tuple[int, float]]:
    out: list[tuple[int, float]] = []
    if not header:
        return out
    for part in header.split(","):
        part = part.strip()
        if ":" not in part:
            continue
        a, b = part.split(":", 1)
        try:
            out.append((int(a), float(b)))
        except ValueError:
            continue
    return out


class Window:
    """Sliding window counted *conservatively*: a request occupies the window from dispatch until its response
    arrives (+ span). The server counts it at some moment in between, so latency spikes (TLS handshakes, slow
    responses followed by fast ones) can never squeeze more than `cap` requests into one server-side window."""
    __slots__ = ("limit", "span", "events")

    def __init__(self, limit: int, span: float):
        self.limit = limit
        self.span = span
        self.events: deque[float] = deque()      # completion times

    @property
    def cap(self) -> int:
        return max(1, int(self.limit * (SAFETY_LONG if self.span >= 60 else SAFETY)))

    def prune(self, now: float) -> None:
        ev, cutoff = self.events, now - self.span
        while ev and ev[0] <= cutoff:
            ev.popleft()

    def wait(self, now: float, inflight: int) -> float:
        self.prune(now)
        n, cap = len(self.events) + inflight, self.cap
        if n < cap:
            return 0.0
        k = n - cap + 1                          # completed events that must expire first
        if k > len(self.events):                 # in-flight requests alone fill the window: poll shortly
            return 0.05
        return self.events[k - 1] + self.span - now + 1e-3


class Limiter:
    def __init__(self, limits: list[tuple[int, float]]):
        self.windows = [Window(l, s) for l, s in limits]
        self.inflight = 0

    def describe(self) -> str:
        return ",".join(f"{w.limit}:{int(w.span) if w.span == int(w.span) else w.span}" for w in self.windows) or "-"

    def wait(self, now: float) -> float:
        return max((w.wait(now, self.inflight) for w in self.windows), default=0.0)

    def start(self) -> None:
        self.inflight += 1

    def end(self, now: float) -> None:
        self.inflight = max(0, self.inflight - 1)
        for w in self.windows:
            w.events.append(now)

    def set_limits(self, limits: list[tuple[int, float]], now: float) -> bool:
        if not limits or sorted((w.limit, w.span) for w in self.windows) == sorted(limits):
            return False
        longest = max(self.windows, key=lambda w: w.span, default=None)
        history = list(longest.events) if longest else []
        new = []
        for l, s in limits:
            w = Window(l, s)
            w.events.extend(t for t in history if t > now - s)
            new.append(w)
        self.windows = new
        return True

    def sync(self, counts: list[tuple[int, float]], now: float) -> None:
        """Server says it has seen `c` requests in window `span`; if that exceeds what we account for (another
        process / previous run used the key) add phantom events so we back off."""
        for c, span in counts:
            for w in self.windows:
                if w.span == span:
                    w.prune(now)
                    missing = c - (len(w.events) + self.inflight)
                    if missing > 0:
                        w.events.extend([now] * missing)


# ----------------------------------------------------------------------------------------------------------------
# jobs / sources / routes
# ----------------------------------------------------------------------------------------------------------------
@dataclass
class Job:
    method: str                                  # method key: spectator | mastery | match | league | featured | status
    path: str
    on_done: Callable[[int, Any], None]          # called with (status, json-or-None); status 200/404/400/... or -1
    params: Optional[dict] = None
    attempts: int = 0
    tries_429: int = 0
    lims: list = field(default_factory=list)     # limiters this attempt occupies (released on completion)


class Source(Protocol):
    method: str

    def pop(self, now: float) -> Optional[Job]: ...


class Route:
    def __init__(self, client: "RiotClient", name: str):
        self.client = client
        self.name = name
        self.app = Limiter(DEV_APP_LIMITS)
        self.methods: dict[str, Limiter] = {}
        self.method_pause: dict[str, float] = {}
        self.pause_until = 0.0
        self.sources: list[tuple[int, int, Source]] = []
        self.retry: list[tuple[float, int, Job]] = []
        self.inflight = 0
        self.sent = 0
        self.wake = asyncio.Event()
        self._seq = itertools.count()

    # -- configuration
    def add_source(self, priority: int, src: Source) -> None:
        self.sources.append((priority, next(self._seq), src))
        self.sources.sort(key=lambda t: (t[0], t[1]))

    def kick(self) -> None:
        self.wake.set()

    # -- limiting
    def method_wait(self, method: str, now: float) -> float:
        w = self.method_pause.get(method, 0.0) - now
        lim = self.methods.get(method)
        if lim is not None:
            w = max(w, lim.wait(now))
        return w

    def ready_in(self, now: float) -> float:
        return max(self.pause_until - now, self.app.wait(now))

    def _record(self, method: str) -> list:
        lims = [self.app]
        lim = self.methods.get(method)
        if lim is not None:
            lims.append(lim)
        for l in lims:
            l.start()
        self.sent += 1
        return lims

    def _release(self, lims: list) -> None:
        now = self.client.clock.now()
        for l in lims:
            l.end(now)

    def _learn(self, headers, method: str) -> None:
        now = self.client.clock.now()
        app = headers.get("X-App-Rate-Limit")
        if app:
            if self.app.set_limits(parse_limits(app), now):
                self.client.log(f"[{self.name}] app rate limit -> {self.app.describe()}")
            self.app.sync(parse_limits(headers.get("X-App-Rate-Limit-Count")), now)
        meth = headers.get("X-Method-Rate-Limit")
        if meth:
            lim = self.methods.get(method)
            if lim is None:
                lim = self.methods[method] = Limiter([])
            lim.set_limits(parse_limits(meth), now)
            lim.sync(parse_limits(headers.get("X-Method-Rate-Limit-Count")), now)

    # -- dispatch
    def _next_job(self, now: float) -> Optional[Job]:
        if self.retry and self.retry[0][0] <= now:
            job = self.retry[0][2]
            if self.method_wait(job.method, now) <= 0:
                heapq.heappop(self.retry)
                return job
        for _, _, src in self.sources:
            if self.method_wait(src.method, now) > 0:
                continue
            job = src.pop(now)
            if job is not None:
                return job
        return None

    async def _idle(self, sim_wait: Optional[float]) -> None:
        real = 0.2 if sim_wait is None else min(0.2, self.client.clock.to_real(sim_wait))
        try:
            await asyncio.wait_for(self.wake.wait(), timeout=max(real, 0.002))
        except asyncio.TimeoutError:
            pass
        self.wake.clear()

    async def run(self) -> None:
        c = self.client
        while not c.closed:
            now = c.clock.now()
            wait = self.ready_in(now)
            if wait > 0:
                await self._idle(wait)
                continue
            if self.inflight >= c.max_inflight:
                await self._idle(0.02 * c.clock.scale)
                continue
            try:
                job = self._next_job(now)
            except Exception:  # a buggy source must never kill the dispatcher
                c.log_exception(f"[{self.name}] source error")
                job = None
            if job is None:
                await self._idle(None)
                continue
            job.lims = self._record(job.method)
            self.inflight += 1
            t = asyncio.create_task(self._exec(job))
            c.tasks.add(t)
            t.add_done_callback(c.tasks.discard)

    # -- execution
    def _finish(self, job: Job, status: int, data: Any) -> None:
        try:
            job.on_done(status, data)
        except Exception:
            self.client.log_exception(f"[{self.name}] handler error for {job.method}")

    def _push_retry(self, job: Job, delay: float) -> None:
        heapq.heappush(self.retry, (self.client.clock.now() + delay, next(self._seq), job))
        self.kick()

    def _retry(self, job: Job, status: int) -> None:
        job.attempts += 1
        if job.attempts > MAX_RETRIES:
            self._finish(job, status if status > 0 else -1, None)
            return
        self._push_retry(job, min(60.0, 2.0 ** job.attempts + random.random()))

    def _on_429(self, job: Job, headers) -> None:
        now = self.client.clock.now()
        typ = (headers.get("X-Rate-Limit-Type") or "").lower()
        ra = headers.get("Retry-After")
        try:
            delay = float(ra) if ra else None
        except ValueError:
            delay = None
        self.client.n429[typ or "unknown"] = self.client.n429.get(typ or "unknown", 0) + 1
        if typ == "method":
            self.method_pause[job.method] = now + (delay or 5.0)
        elif typ == "application":
            self.pause_until = now + (delay or 5.0)
        job.tries_429 += 1
        if job.tries_429 > MAX_429_RETRIES:
            self._finish(job, 429, None)
            return
        if delay is None:
            delay = min(30.0, 2.0 ** job.tries_429) + random.random()
        self._push_retry(job, delay)

    async def _exec(self, job: Job) -> None:
        c = self.client
        status = -1
        try:
            async with c.session.get(c.url(self.name, job.path), params=job.params, headers=c.headers) as r:
                status = r.status
                self._learn(r.headers, job.method)
                if status == 200:
                    data = await r.json(content_type=None)
                    self._finish(job, 200, data)
                elif status == 404:
                    self._finish(job, 404, None)
                elif status == 429:
                    self._on_429(job, r.headers)
                elif status == 403 and job.method == "featured":
                    self._finish(job, 403, None)     # endpoint not allowed for this key type, key itself is fine
                elif status in (401, 403):
                    c.on_key_invalid(status)
                elif status in (400, 415):
                    self._finish(job, status, None)
                else:
                    self._retry(job, status)
        except asyncio.CancelledError:
            raise
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError):
            status = -1
            if not c.closed:
                self._retry(job, -1)
        finally:
            self._release(job.lims)
            job.lims = []
            self.inflight -= 1
            c.count(self.name, job.method, status)

    async def fetch_now(self, method: str, path: str, retries: int = 2) -> tuple[int, Any, dict]:
        """Direct request that waits for the limiter (used by `check` and start-up probes)."""
        c = self.client
        last: tuple[int, Any, dict] = (-1, None, {})
        for attempt in range(retries + 1):
            while True:
                now = c.clock.now()
                w = max(self.ready_in(now), self.method_wait(method, now))
                if w <= 0:
                    break
                await c.clock.sleep(w)
            lims = self._record(method)
            try:
                async with c.session.get(c.url(self.name, path), headers=c.headers) as r:
                    self._release(lims)
                    lims = []
                    self._learn(r.headers, method)
                    data = None
                    if r.status == 200:
                        data = await r.json(content_type=None)
                    c.count(self.name, method, r.status)
                    last = (r.status, data, dict(r.headers))
                    if r.status == 429:
                        await c.clock.sleep(float(r.headers.get("Retry-After") or 2))
                        continue
                    if r.status >= 500:
                        await asyncio.sleep(1.0 + attempt)
                        continue
                    return last
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError) as e:
                self._release(lims)
                c.count(self.name, method, -1)
                last = (-1, None, {"error": f"{type(e).__name__}: {e}"})
                await asyncio.sleep(0.5 + attempt)
        return last


class RiotClient:
    def __init__(self, key: str, clock: Clock, base_url: Optional[str] = None, max_inflight: int = 12,
                 logger: Optional[Callable[[str], None]] = None):
        self._key = key
        self.clock = clock
        self.base_url = base_url.rstrip("/") if base_url else None
        self.max_inflight = max_inflight
        self.routes: dict[str, Route] = {}
        self.closed = False
        self.fatal: Optional[BaseException] = None
        self.stop_event = asyncio.Event()
        self.tasks: set[asyncio.Task] = set()
        self.req_counts: dict[tuple[str, str, int], int] = {}
        self.n429: dict[str, int] = {}
        self.exceptions = 0
        self._logger = logger or (lambda s: print(s, flush=True))
        self.session: aiohttp.ClientSession = None  # type: ignore[assignment]
        self._runners: list[asyncio.Task] = []

    @property
    def headers(self) -> dict[str, str]:
        return {"X-Riot-Token": self._key}

    def __repr__(self) -> str:  # never leak the key
        return f"<RiotClient routes={list(self.routes)}>"

    async def open(self) -> None:
        self.session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=20, connect=10),
            connector=aiohttp.TCPConnector(limit=160, limit_per_host=24, ttl_dns_cache=600),
        )

    async def close(self) -> None:
        self.closed = True
        for t in self._runners:
            t.cancel()
        pending = [t for t in self.tasks if not t.done()]
        if pending:
            await asyncio.wait(pending, timeout=5)
        if self.session is not None:
            await self.session.close()

    def url(self, route: str, path: str) -> str:
        if self.base_url:
            return f"{self.base_url}/{route.lower()}{path}"
        return f"https://{route.lower()}.api.riotgames.com{path}"

    def route(self, name: str) -> Route:
        r = self.routes.get(name)
        if r is None:
            r = self.routes[name] = Route(self, name)
        return r

    def start(self) -> None:
        for r in self.routes.values():
            self._runners.append(asyncio.create_task(r.run()))

    def count(self, route: str, method: str, status: int) -> None:
        k = (route, method, status)
        self.req_counts[k] = self.req_counts.get(k, 0) + 1

    def on_key_invalid(self, status: int) -> None:
        if self.fatal is None:
            self.fatal = KeyInvalid(f"HTTP {status}: {KEY_INVALID_MSG}")
            self.log(f"FATAL: {self.fatal}")
        self.stop_event.set()

    def log(self, msg: str) -> None:
        self._logger(msg)

    def log_exception(self, where: str) -> None:
        self.exceptions += 1
        self._logger(f"EXCEPTION {where}:\n{traceback.format_exc()}")


def load_key(root: Path) -> Optional[str]:
    key = os.environ.get("RIOT_API_KEY", "").strip()
    if key:
        return key
    env = root / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line.startswith("RIOT_API_KEY") and "=" in line:
                return line.split("=", 1)[1].strip().strip('"').strip("'") or None
    return None
