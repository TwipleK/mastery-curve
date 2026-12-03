"""SQLite storage for the crawler. Schema per SPEC.md §2 (+ crawler-private tables).

All writes go through `Database.exec()` which only appends to an in-memory list; a single flusher task applies
the batch in a worker thread every ~1 s, so the event loop never blocks on disk I/O.
"""
from __future__ import annotations

import asyncio
import sqlite3
import threading
import traceback
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS games (
  platform        TEXT    NOT NULL,
  game_id         INTEGER NOT NULL,
  match_id        TEXT    NOT NULL,
  region          TEXT    NOT NULL,
  queue_id        INTEGER NOT NULL,
  game_start      INTEGER,
  discovered_at   INTEGER NOT NULL,
  tier_hint       TEXT,
  source          TEXT,
  status          TEXT    NOT NULL,
  game_duration   INTEGER,
  game_version    TEXT,
  game_end        INTEGER,
  result_attempts INTEGER NOT NULL DEFAULT 0,
  next_result_check INTEGER,
  PRIMARY KEY (platform, game_id)
);

CREATE TABLE IF NOT EXISTS participants (
  platform          TEXT    NOT NULL,
  game_id           INTEGER NOT NULL,
  puuid             TEXT    NOT NULL,
  champion_id       INTEGER NOT NULL,
  team_id           INTEGER NOT NULL,
  mastery_points    INTEGER,
  mastery_level     INTEGER,
  mastery_last_play INTEGER,
  mastery_status    TEXT,
  mastery_fetched_at INTEGER,
  win               INTEGER,
  position          TEXT,
  PRIMARY KEY (platform, game_id, puuid)
);

CREATE TABLE IF NOT EXISTS bans (
  platform TEXT NOT NULL, game_id INTEGER NOT NULL, team_id INTEGER NOT NULL,
  pick_turn INTEGER NOT NULL, champion_id INTEGER NOT NULL,
  PRIMARY KEY (platform, game_id, team_id, pick_turn)
);

CREATE VIEW IF NOT EXISTS samples AS
SELECT p.platform, p.game_id, g.region, g.game_start, g.game_version, g.tier_hint,
       p.champion_id, p.position, p.mastery_points, p.mastery_level, p.win
FROM participants p JOIN games g USING (platform, game_id)
WHERE g.status = 'done' AND g.queue_id = 420
  AND p.mastery_status IN ('ok','none') AND p.win IS NOT NULL;

-- crawler-private ---------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS candidates (
  platform  TEXT NOT NULL,
  puuid     TEXT NOT NULL,
  tier_hint TEXT,
  ref_time  REAL,              -- sim/epoch seconds of the game end that made them a candidate (NULL = ladder seed)
  misses    INTEGER NOT NULL DEFAULT 0,
  source    TEXT,
  streak    INTEGER NOT NULL DEFAULT 0,   -- consecutive chained games observed (probe priority)
  PRIMARY KEY (platform, puuid)
);
CREATE TABLE IF NOT EXISTS seed_cursor (
  platform TEXT NOT NULL, key TEXT NOT NULL, fetched_at INTEGER NOT NULL, entries INTEGER,
  PRIMARY KEY (platform, key)
);
CREATE TABLE IF NOT EXISTS request_stats (
  route TEXT NOT NULL, kind TEXT NOT NULL, status INTEGER NOT NULL, count INTEGER NOT NULL,
  PRIMARY KEY (route, kind, status)
);
CREATE TABLE IF NOT EXISTS probe_stats (key TEXT PRIMARY KEY, hits INTEGER NOT NULL, trials INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS seen_matches (match_id TEXT PRIMARY KEY, seen_at INTEGER NOT NULL);  -- discovery dedupe
CREATE TABLE IF NOT EXISTS crawl_meta (key TEXT PRIMARY KEY, value TEXT);
CREATE INDEX IF NOT EXISTS idx_games_status ON games(status);
CREATE INDEX IF NOT EXISTS idx_games_end ON games(game_end);
"""


class Database:
    def __init__(self, path: Path, logger: Optional[Callable[[str], None]] = None):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.conn = sqlite3.connect(str(path), check_same_thread=False, timeout=30)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.execute("PRAGMA busy_timeout=30000")
        self.conn.executescript(SCHEMA)
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(candidates)")}
        if "streak" not in cols:                       # databases created before candidate streaks existed
            self.conn.execute("ALTER TABLE candidates ADD COLUMN streak INTEGER NOT NULL DEFAULT 0")
        self.conn.commit()
        self._pending: list[tuple[str, tuple]] = []
        self._lock = asyncio.Lock()
        self._thread_lock = threading.Lock()
        self._log = logger or print
        self.errors = 0

    # ---- reads (start-up / stats only; synchronous)
    def query(self, sql: str, params: Iterable[Any] = ()) -> list[tuple]:
        with self._thread_lock:
            return self.conn.execute(sql, tuple(params)).fetchall()

    def scalar(self, sql: str, params: Iterable[Any] = ()) -> Any:
        rows = self.query(sql, params)
        return rows[0][0] if rows else None

    # ---- writes
    def exec(self, sql: str, params: tuple = ()) -> None:
        self._pending.append((sql, params))

    def _apply(self, ops: list[tuple[str, tuple]]) -> None:
        with self._thread_lock:
            cur = self.conn.cursor()
            i = 0
            while i < len(ops):
                sql = ops[i][0]
                j = i
                while j < len(ops) and ops[j][0] == sql:
                    j += 1
                try:
                    cur.executemany(sql, [p for _, p in ops[i:j]])
                except Exception:
                    self.errors += 1
                    self._log(f"DB error on: {sql[:80]}\n{traceback.format_exc()}")
                i = j
            self.conn.commit()

    async def flush(self) -> None:
        async with self._lock:
            if not self._pending:
                return
            ops, self._pending = self._pending, []
            await asyncio.to_thread(self._apply, ops)

    def flush_sync(self) -> None:
        ops, self._pending = self._pending, []
        if ops:
            self._apply(ops)

    async def flusher(self, interval_real: float = 1.0) -> None:
        while True:
            await asyncio.sleep(interval_real)
            try:
                await self.flush()
            except Exception:
                self.errors += 1
                self._log(f"DB flush error\n{traceback.format_exc()}")

    def close(self) -> None:
        self.flush_sync()
        with self._thread_lock:
            self.conn.close()
