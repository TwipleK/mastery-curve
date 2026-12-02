"""Create a synthetic crawl database (data/synth.sqlite) with exactly the SPEC §2 schema.

Every champion gets a hidden "true" win-rate-vs-mastery curve; games are simulated so that exactly one team wins
(logit P(team 100 wins) = sum of team-100 strengths - sum of team-200 strengths + side/skill noise). The true
*marginal* per-champion curves P(win | champion, mastery) are written to data/synth_truth.json for validation.

    .venv/Scripts/python analysis/synth_db.py [--games 60000] [--seed 7] [--out data/synth.sqlite]
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ddragon  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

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
"""

ROLES = ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"]
# role affinity per Data Dragon tag (first tag counts double)
TAG_ROLE = {
    "Fighter":  [0.55, 0.35, 0.08, 0.01, 0.01],
    "Tank":     [0.45, 0.25, 0.02, 0.01, 0.27],
    "Mage":     [0.06, 0.04, 0.60, 0.10, 0.20],
    "Assassin": [0.15, 0.40, 0.43, 0.01, 0.01],
    "Marksman": [0.04, 0.01, 0.10, 0.84, 0.01],
    "Support":  [0.02, 0.02, 0.06, 0.02, 0.88],
}
PLATFORMS = [  # platform, region, weight
    ("EUW1", "europe", 0.27), ("NA1", "americas", 0.18), ("KR", "asia", 0.20), ("EUN1", "europe", 0.10),
    ("BR1", "americas", 0.08), ("VN2", "sea", 0.07), ("TR1", "europe", 0.04), ("JP1", "asia", 0.03),
    ("LA1", "americas", 0.03),
]
TIERS = [("IRON", .04), ("BRONZE", .10), ("SILVER", .16), ("GOLD", .18), ("PLATINUM", .15), ("EMERALD", .14),
         ("DIAMOND", .10), ("MASTER", .04), ("GRANDMASTER", .01), ("CHALLENGER", .005), (None, .075)]

SKILL_SD = 0.30      # per-participant performance noise (logits)
SIDE_ADV = 0.04      # blue-side advantage (logits, team 100)


def log_grid(n=60, lo=1000.0, hi=2_000_000.0):
    return np.exp(np.linspace(np.log(lo), np.log(hi), n))


def true_eta(par, m):
    """Latent strength (logits) of champion `par` at mastery m (array). m == 0 = first game."""
    m = np.asarray(m, dtype=float)
    x = np.log10(np.maximum(m, 1000.0))
    s = 1.0 / (1.0 + np.exp(-(x - par["x0"]) / par["w"]))
    eta = par["offset"] + par["amp"] * (s - 1.0) - par["decline"] * np.maximum(0.0, x - 5.7)
    eta = eta - par["fg_pen"] * (m == 0)
    return eta


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--games", type=int, default=60000)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default=os.path.join(ROOT, "data", "synth.sqlite"))
    ap.add_argument("--truth", default=os.path.join(ROOT, "data", "synth_truth.json"))
    args = ap.parse_args()
    t0 = time.time()
    rng = np.random.default_rng(args.seed)
    ddv, champs = ddragon.champions()
    C = len(champs)
    patch_main = ".".join(ddv.split(".")[:2])
    major, minor = (int(p) for p in patch_main.split("."))
    patches = [(f"{major}.{minor}", 0.72), (f"{major}.{minor - 1}", 0.26), (f"{major}.{minor - 2}", 0.02)]

    # ---------------- champion parameters ----------------
    params = []
    role_w = np.zeros((C, 5))
    for i, c in enumerate(champs):
        tags = c["tags"] or ["Fighter"]
        rw = np.zeros(5)
        for j, t in enumerate(tags):
            rw += np.array(TAG_ROLE.get(t, [0.2] * 5)) * (2.0 if j == 0 else 1.0)
        rw = rw / rw.sum()
        rw = rw * rng.uniform(0.6, 1.4, 5)
        rw[rw < 0.03] *= 0.2
        role_w[i] = rw / rw.sum()
        steep = any(t in ("Assassin", "Marksman") for t in tags)
        if rng.random() < 0.15:
            amp = rng.uniform(0.0, 0.06)                 # essentially flat
        else:
            amp = rng.uniform(0.05, 0.30) + (rng.uniform(0.05, 0.15) if steep else 0.0)
        amp = float(min(amp, 0.45))
        params.append({
            "id": c["id"], "key": c["key"], "name": c["name"],
            "offset": float(rng.normal(0.0, 0.08)),
            "amp": amp,
            "x0": float(rng.uniform(3.8, 4.9)),             # half-way point of the learning curve (6k..80k points)
            "w": float(rng.uniform(0.15, 0.40)),
            "fg_pen": float(rng.uniform(0.0, 0.30)),
            "decline": float(rng.uniform(0.0, 0.15)) if rng.random() < 0.3 else 0.0,
            "median_mastery": float(np.exp(rng.uniform(np.log(40e3), np.log(400e3)))),
            "sigma_mastery": float(rng.uniform(1.0, 1.4)),
            "first_game_rate": float(rng.uniform(0.01, 0.04)),
        })
    # popularity: Zipf-ish over a random order, a few very rare champions
    order = rng.permutation(C)
    pop = np.empty(C)
    pop[order] = 1.0 / np.arange(1, C + 1) ** 0.55
    rare = rng.choice(C, size=4, replace=False)
    pop[rare] *= rng.uniform(0.03, 0.08, 4)
    pop /= pop.sum()
    for i in range(C):
        params[i]["popularity"] = float(pop[i])
    ban_w = pop * np.exp(rng.normal(0, 0.9, C))  # ban appeal (popular + random "OP" factor)

    # ---------------- games ----------------
    G = args.games
    # bans: 10 per game, Gumbel top-k without replacement
    gl = np.log(ban_w)[None, :] + rng.gumbel(size=(G, C))
    bans_idx = np.argpartition(-gl, 10, axis=1)[:, :10]
    rng.permuted(bans_idx, axis=1, out=bans_idx)
    del gl
    banned = np.zeros((G, C), dtype=bool)
    np.put_along_axis(banned, bans_idx, True, axis=1)

    picks = np.zeros((G, 10), dtype=np.int64)   # slot s: team = 100 if s < 5, role = s % 5
    taken = banned.copy()
    logp_role = np.log(pop[:, None] * role_w + 1e-12)  # C x 5
    for s in range(10):
        r = s % 5
        sc = logp_role[None, :, r] + rng.gumbel(size=(G, C))
        sc[taken] = -np.inf
        pk = np.argmax(sc, axis=1)
        picks[:, s] = pk
        taken[np.arange(G), pk] = True
    del taken, sc

    # masteries
    P = picks.reshape(-1)
    med = np.array([p["median_mastery"] for p in params])[P]
    sig = np.array([p["sigma_mastery"] for p in params])[P]
    fgr = np.array([p["first_game_rate"] for p in params])[P]
    m = np.exp(np.log(med) + sig * rng.normal(size=P.size))
    m = np.clip(np.round(m), 1, 6_000_000).astype(np.int64)
    # very low but non-zero mastery is common (a few games): mixture component
    few = rng.random(P.size) < 0.06
    m[few] = rng.integers(100, 8000, few.sum())
    first = rng.random(P.size) < fgr
    m[first] = 0

    # latent strength per participant
    eta = np.empty(P.size)
    for i in range(C):
        sel = P == i
        if sel.any():
            eta[sel] = true_eta(params[i], m[sel])
    perf = eta + rng.normal(0, SKILL_SD, P.size)
    perf2 = perf.reshape(G, 10)
    diff = perf2[:, :5].sum(1) - perf2[:, 5:].sum(1) + SIDE_ADV
    p100 = 1.0 / (1.0 + np.exp(-diff))
    win100 = rng.random(G) < p100
    win = np.where(np.arange(10)[None, :] < 5, win100[:, None], ~win100[:, None]).reshape(-1).astype(np.int64)

    # "d" = everything except the participant's own champion strength, from the participant's perspective
    team_sign = np.where(np.arange(10) < 5, 1.0, -1.0)
    d = (diff[:, None] * team_sign[None, :]).reshape(-1) - eta
    d_q = np.quantile(d, (np.arange(400) + 0.5) / 400)

    def marginal(par, mm):
        e = true_eta(par, mm)
        return (1.0 / (1.0 + np.exp(-(np.asarray(e)[..., None] + d_q[None, :])))).mean(-1)

    # ---------------- game metadata ----------------
    plat_i = rng.choice(len(PLATFORMS), size=G, p=np.array([w for *_, w in PLATFORMS]) / sum(w for *_, w in PLATFORMS))
    tw = np.array([w for _, w in TIERS])
    tier_i = rng.choice(len(TIERS), size=G, p=tw / tw.sum())
    pw = np.array([w for _, w in patches])
    patch_i = rng.choice(len(patches), size=G, p=pw / pw.sum())
    now_ms = int(time.time() * 1000)
    # older patches -> older games
    age_days = np.where(patch_i == 0, rng.uniform(0, 9, G), np.where(patch_i == 1, rng.uniform(9, 23, G),
                                                                      rng.uniform(23, 26, G)))
    game_start = (now_ms - age_days * 86400e3).astype(np.int64)
    dur = rng.normal(1750, 330, G).clip(900, 3200).astype(np.int64)
    status = np.full(G, "done", dtype=object)
    u = rng.random(G)
    status[u < 0.010] = "remake"
    status[(u >= 0.010) & (u < 0.016)] = "failed"
    status[(u >= 0.016) & (u < 0.021)] = "live"
    queue = np.where(rng.random(G) < 0.002, 440, 420)
    dur[status == "remake"] = rng.integers(180, 240, (status == "remake").sum())

    # per-platform increasing game ids
    game_id = np.zeros(G, dtype=np.int64)
    srt = np.argsort(game_start, kind="stable")
    base = {p: rng.integers(6_000_000_000, 7_500_000_000) for p, *_ in PLATFORMS}
    cnt = {p: 0 for p, *_ in PLATFORMS}
    for g in srt:
        pl = PLATFORMS[plat_i[g]][0]
        cnt[pl] += int(rng.integers(1, 40))
        game_id[g] = base[pl] + cnt[pl]

    # ---------------- write sqlite ----------------
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    for ext in ("", "-wal", "-shm"):
        if os.path.exists(args.out + ext):
            os.remove(args.out + ext)
    con = sqlite3.connect(args.out)
    con.executescript(SCHEMA)
    games_rows = []
    for g in range(G):
        pl, reg, _ = PLATFORMS[plat_i[g]]
        st = status[g]
        ver = f"{patches[patch_i[g]][0]}.{int(rng.integers(300, 800))}.{int(rng.integers(1000, 9999))}" \
            if st in ("done", "remake") else None
        gs = int(game_start[g])
        end = gs + int(dur[g]) * 1000 if st in ("done", "remake") else None
        games_rows.append((
            pl, int(game_id[g]), f"{pl}_{int(game_id[g])}", reg, int(queue[g]), gs, gs + int(rng.integers(30, 400)) * 1000,
            TIERS[tier_i[g]][0], "probe" if rng.random() < 0.93 else "featured", st,
            int(dur[g]) if st in ("done", "remake") else None, ver, end,
            int(rng.integers(1, 3)) if st != "live" else 0, None if st != "live" else gs + 1800_000,
        ))
    con.executemany("INSERT INTO games VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", games_rows)

    cid = np.array([c["id"] for c in champs])
    gidx = np.repeat(np.arange(G), 10)
    slot = np.tile(np.arange(10), G)
    ms = rng.random(P.size)
    puuids = rng.integers(0, 2**62, P.size)
    part_rows = []
    for k in range(P.size):
        g = gidx[k]
        pl = PLATFORMS[plat_i[g]][0]
        st = status[g]
        mp = int(m[k])
        gs = int(game_start[g])
        if mp == 0:
            mstat, last, lvl = "none", None, None
        else:
            mstat, last = "ok", gs - int(rng.integers(3600, 60 * 86400)) * 1000
            lvl = 1 + int(mp >= 1800) + int(mp >= 6000) + int(mp >= 12600) + int(mp >= 21600) \
                + max(0, (mp - 21600) // 11000)
        if ms[k] < 0.010 and mp > 0:
            mstat, last = "stale", gs + int(rng.integers(1, 600)) * 1000
        elif ms[k] > 0.997:
            mstat, mp, lvl, last = "error", None, None, None
        w = int(win[k]) if st in ("done", "remake") else None
        pos = ROLES[slot[k] % 5] if st in ("done", "remake") else None
        if pos is not None and ms[k] > 0.4 and ms[k] < 0.403:
            pos = ""
        part_rows.append((pl, int(game_id[g]), f"synth-{puuids[k]:016x}", int(cid[P[k]]), 100 if slot[k] < 5 else 200,
                          mp, lvl, last, mstat, gs + 60_000, w, pos))
    con.executemany("INSERT INTO participants VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", part_rows)

    ban_rows = []
    nob = rng.random((G, 10)) < 0.02
    for g in range(G):
        pl = PLATFORMS[plat_i[g]][0]
        for t in range(10):
            ch = -1 if nob[g, t] else int(cid[bans_idx[g, t]])
            ban_rows.append((pl, int(game_id[g]), 100 if t % 2 == 0 else 200, t + 1, ch))
    con.executemany("INSERT INTO bans VALUES (?,?,?,?,?)", ban_rows)
    con.commit()
    n_samples = con.execute("SELECT COUNT(*) FROM samples").fetchone()[0]
    con.close()

    # ---------------- truth ----------------
    grid = log_grid()
    truth = {
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "seed": args.seed, "games": G, "ddragonVersion": ddv,
        "curveGrid": [float(v) for v in grid],
        "dQuantiles": [float(v) for v in d_q],
        "note": "true marginal P(win | champion, pre-game mastery) = mean_q sigmoid(eta(m) + dQuantiles[q]); "
                "eta(m) = offset + amp*(sigmoid((x-x0)/w)-1) - decline*max(0,x-5.7) - fg_pen*[m==0], "
                "x = log10(max(m,1000))",
        "champions": [],
    }
    for i, par in enumerate(params):
        n_i = int((P == i).sum())
        truth["champions"].append({
            **par, "nSimulated": n_i,
            "curve": [round(float(v), 6) for v in marginal(par, grid)],
            "firstGame": round(float(marginal(par, np.array([0.0]))[0]), 6),
        })
    with open(args.truth, "w", encoding="utf-8") as f:
        json.dump(truth, f, indent=1)
    print(f"wrote {args.out}: {G} games, {P.size} participants, {n_samples} usable samples; "
          f"truth -> {args.truth}  ({time.time() - t0:.1f}s)")


if __name__ == "__main__":
    main()
