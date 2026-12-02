"""Validate a mastery.json against the SPEC §3 contract; on synthetic data also check recovery of the true curves.

    .venv/Scripts/python analysis/validate.py [--json web/public/data/mastery.json]
                                              [--truth data/synth_truth.json] [--db data/synth.sqlite]

Exit code 1 if any contract error is found. Truth comparison runs when meta.synthetic is true and the truth file
exists (the db is used to get the global mastery distribution for the low/high range truth).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sqlite3
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SPEC_BINS = [(0, 0, "First game"), (1, 5000, "<5k"), (5000, 15000, "5k–15k"), (15000, 30000, "15k–30k"),
             (30000, 60000, "30k–60k"), (60000, 100000, "60k–100k"), (100000, 200000, "100k–200k"),
             (200000, 400000, "200k–400k"), (400000, 800000, "400k–800k"), (800000, None, "800k+")]
ROLES = {"TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"}
TOL = 1.5e-4   # rounding tolerance (values are rounded to 4 decimals)


class Checker:
    def __init__(self):
        self.errors = []
        self.warnings = []

    def err(self, path, msg):
        self.errors.append(f"{path}: {msg}")

    def warn(self, path, msg):
        self.warnings.append(f"{path}: {msg}")

    def typ(self, path, v, kinds, nullable=False):
        if v is None:
            if not nullable:
                self.err(path, "is null")
            return False
        ok = False
        for k in kinds:
            if k is int and isinstance(v, int) and not isinstance(v, bool):
                ok = True
            elif k is float and isinstance(v, (int, float)) and not isinstance(v, bool):
                ok = ok or math.isfinite(v)
            elif k is str and isinstance(v, str):
                ok = True
            elif k is bool and isinstance(v, bool):
                ok = True
            elif k is list and isinstance(v, list):
                ok = True
            elif k is dict and isinstance(v, dict):
                ok = True
        if not ok:
            self.err(path, f"bad type {type(v).__name__} ({v!r:.40})")
        return ok

    def prob(self, path, v, nullable=True):
        if self.typ(path, v, [float], nullable) and not (0.0 <= v <= 1.0):
            self.err(path, f"probability out of [0,1]: {v}")

    def ordered(self, path, lo, mid, hi):
        if None in (lo, mid, hi):
            if not (lo is None and mid is None and hi is None) and mid is not None:
                self.err(path, f"partial interval lo={lo} wr={mid} hi={hi}")
            return
        if not (lo - TOL <= mid <= hi + TOL):
            self.err(path, f"not lo <= wr <= hi: {lo} {mid} {hi}")

    def keys(self, path, obj, required):
        if not isinstance(obj, dict):
            self.err(path, "not an object")
            return False
        miss = [k for k in required if k not in obj]
        if miss:
            self.err(path, f"missing keys {miss}")
        return not miss


def check_range(ck, path, r):
    if not ck.keys(path, r, ["n", "wrRaw", "wr", "lo95", "hi95"]):
        return
    ck.typ(path + ".n", r["n"], [int])
    for k in ("wrRaw", "wr", "lo95", "hi95"):
        ck.prob(f"{path}.{k}", r[k])
    ck.ordered(path, r["lo95"], r["wr"], r["hi95"])
    if r["n"] == 0 and r["wrRaw"] is not None:
        ck.err(path, "wrRaw must be null when n == 0")


def check_block(ck, path, b, n_bins, n_grid, is_champ, curve_nullable=False):
    if not ck.keys(path, b, ["n", "wins", "wr", "bins", "curve", "firstGame", "low", "high"]):
        return
    ck.typ(path + ".n", b["n"], [int])
    ck.typ(path + ".wins", b["wins"], [int])
    ck.prob(path + ".wr", b["wr"], nullable=(b["n"] == 0))
    if b["n"] and b["wr"] is not None and abs(b["wr"] - b["wins"] / b["n"]) > TOL:
        ck.err(path, "wr != wins/n")
    if not isinstance(b["bins"], list) or len(b["bins"]) != n_bins:
        ck.err(path + ".bins", f"length {len(b['bins']) if isinstance(b['bins'], list) else '?'} != {n_bins}")
    else:
        tot = 0
        for i, s in enumerate(b["bins"]):
            p = f"{path}.bins[{i}]"
            if not ck.keys(p, s, ["n", "wins", "wr", "lo95", "hi95", "wrAdj"]):
                continue
            ck.typ(p + ".n", s["n"], [int])
            ck.typ(p + ".wins", s["wins"], [int])
            tot += s["n"]
            for k in ("wr", "lo95", "hi95", "wrAdj"):
                ck.prob(f"{p}.{k}", s[k])
            ck.ordered(p, s["lo95"], s["wr"], s["hi95"])
            if s["n"] == 0 and s["wr"] is not None:
                ck.err(p, "wr must be null when n == 0")
            if s["n"] > 0 and abs(s["wr"] - s["wins"] / s["n"]) > TOL:
                ck.err(p, "wr != wins/n")
            if b["n"] > 0 and s["wrAdj"] is None:
                ck.err(p, "wrAdj missing although the block has data")
        if tot != b["n"]:
            ck.err(path + ".bins", f"sum of bin n {tot} != n {b['n']}")
    if not isinstance(b["curve"], list) or len(b["curve"]) != n_grid:
        ck.err(path + ".curve", f"length != curveGrid ({n_grid})")
    else:
        for i, pt in enumerate(b["curve"]):
            p = f"{path}.curve[{i}]"
            if not ck.keys(p, pt, ["wr", "lo", "hi"]):
                continue
            nullable = b["n"] == 0 and curve_nullable
            for k in ("wr", "lo", "hi"):
                ck.prob(f"{p}.{k}", pt[k], nullable=nullable)
            ck.ordered(p, pt["lo"], pt["wr"], pt["hi"])
    for k in ("firstGame", "low", "high"):
        check_range(ck, f"{path}.{k}", b[k])
    if b["n"] > 0:
        if b["low"]["n"] > 0 and b["low"]["wr"] is None:
            ck.err(path + ".low", "wr null although there is data")
    else:
        for k in ("firstGame", "low", "high"):
            if b[k]["wr"] is not None:
                ck.err(f"{path}.{k}", "model wr present without any data")


def check_contract(d, ck, ddragon_champs=None):
    if not ck.keys("$", d, ["meta", "global", "champions"]):
        return
    m = d["meta"]
    req = ["generatedAt", "synthetic", "queue", "games", "samples", "firstGameAt", "lastGameAt", "patches",
           "platforms", "tiers", "ddragonVersion", "bins", "lowRange", "highRange", "curveGrid", "method"]
    if not ck.keys("meta", m, req):
        return
    ck.typ("meta.generatedAt", m["generatedAt"], [str])
    ck.typ("meta.synthetic", m["synthetic"], [bool])
    ck.typ("meta.queue", m["queue"], [str])
    ck.typ("meta.games", m["games"], [int])
    ck.typ("meta.samples", m["samples"], [int])
    for k in ("firstGameAt", "lastGameAt"):
        ck.typ("meta." + k, m[k], [str], nullable=m["games"] == 0)
    for k, f in (("patches", "patch"), ("platforms", "platform"), ("tiers", "tier")):
        if ck.typ("meta." + k, m[k], [list]):
            prev = None
            tot = 0
            for i, e in enumerate(m[k]):
                if ck.keys(f"meta.{k}[{i}]", e, [f, "games"]):
                    ck.typ(f"meta.{k}[{i}].{f}", e[f], [str])
                    ck.typ(f"meta.{k}[{i}].games", e["games"], [int])
                    if prev is not None and e["games"] > prev:
                        ck.err(f"meta.{k}", "not sorted by games desc")
                    prev = e["games"]
                    tot += e["games"]
            if tot != m["games"]:
                ck.err(f"meta.{k}", f"games sum {tot} != meta.games {m['games']}")
    ck.typ("meta.ddragonVersion", m["ddragonVersion"], [str])
    bins = m["bins"]
    if [(b.get("lo"), b.get("hi"), b.get("label")) for b in bins] != SPEC_BINS:
        ck.err("meta.bins", "differs from SPEC §3.1")
    if m["lowRange"] != {"lo": 0, "hi": 30000}:
        ck.warn("meta.lowRange", f"non-default {m['lowRange']}")
    if m["highRange"] != {"lo": 200000, "hi": None}:
        ck.warn("meta.highRange", f"non-default {m['highRange']}")
    g = m["curveGrid"]
    if not (isinstance(g, list) and len(g) >= 20 and all(isinstance(v, (int, float)) for v in g)):
        ck.err("meta.curveGrid", "bad")
        return
    if any(b <= a for a, b in zip(g, g[1:])):
        ck.err("meta.curveGrid", "not strictly increasing")
    if abs(g[0] - 1000) > 1 or abs(g[-1] - 2_000_000) > 1:
        ck.err("meta.curveGrid", f"range {g[0]}..{g[-1]} != 1000..2000000")
    ck.typ("meta.method", m["method"], [str])
    if len(m["method"]) < 100:
        ck.err("meta.method", "too short")
    nb, ng = len(bins), len(g)
    g_empty = d["global"]["n"] == 0
    check_block(ck, "global", d["global"], nb, ng, False, curve_nullable=True)
    if d["global"]["n"] != m["samples"]:
        ck.err("global.n", f"{d['global']['n']} != meta.samples {m['samples']}")
    champs = d["champions"]
    if not ck.typ("champions", champs, [list]):
        return
    ids = set()
    tot_n = 0
    for i, c in enumerate(champs):
        p = f"champions[{i}]({c.get('key', '?')})"
        if not ck.keys(p, c, ["id", "key", "name", "title", "tags", "pickRate", "banRate", "roles", "medianMastery",
                              "delta", "breakeven", "confidence"]):
            continue
        check_block(ck, p, c, nb, ng, True, curve_nullable=g_empty)  # n=0 champs use the global curve
        ck.typ(p + ".id", c["id"], [int])
        if c["id"] in ids:
            ck.err(p, "duplicate id")
        ids.add(c["id"])
        for k in ("key", "name", "title"):
            ck.typ(f"{p}.{k}", c[k], [str])
        if ck.typ(p + ".tags", c["tags"], [list]) and not all(isinstance(t, str) for t in c["tags"]):
            ck.err(p + ".tags", "non-string tag")
        ck.prob(p + ".pickRate", c["pickRate"], nullable=False)
        ck.prob(p + ".banRate", c["banRate"], nullable=False)
        if m["games"] and abs(c["pickRate"] - c["n"] / m["games"]) > TOL:
            ck.err(p + ".pickRate", "!= n / meta.games")
        tot_n += c["n"]
        if ck.typ(p + ".roles", c["roles"], [list]):
            prev = 2
            for r in c["roles"]:
                if r.get("role") not in ROLES:
                    ck.err(p + ".roles", f"bad role {r.get('role')}")
                s = r.get("share")
                if not isinstance(s, (int, float)) or s < 0.05 - 1e-9 or s > 1 or s > prev + 1e-12:
                    ck.err(p + ".roles", f"bad share / order {s}")
                prev = s if isinstance(s, (int, float)) else prev
        ck.typ(p + ".medianMastery", c["medianMastery"], [int], nullable=c["n"] == 0)
        if c["low"]["wr"] is not None and c["high"]["wr"] is not None:
            if c["delta"] is None or abs(c["delta"] - (c["high"]["wr"] - c["low"]["wr"])) > 2 * TOL:
                ck.err(p + ".delta", "!= high.wr - low.wr")
        elif c["delta"] is not None:
            ck.err(p + ".delta", "present although low/high wr missing")
        be = c["breakeven"]
        if c["n"] > 0:
            wr = [pt["wr"] for pt in c["curve"]]
            idx = next((j for j, v in enumerate(wr) if v >= 0.5), None)
            exp_be = None if idx is None else (0 if idx == 0 else g[idx])
            if be != exp_be:
                ck.err(p + ".breakeven", f"{be} != expected {exp_be}")
        elif be is not None:
            ck.err(p + ".breakeven", "present without data")
        if c["confidence"] not in ("high", "medium", "low"):
            ck.err(p + ".confidence", f"bad value {c['confidence']}")
    if tot_n > m["samples"]:
        ck.err("champions", "sum of n > meta.samples")
    if ddragon_champs is not None:
        missing = {c["id"] for c in ddragon_champs} - ids
        if missing:
            ck.err("champions", f"missing Data Dragon champions {sorted(missing)[:10]}...")


# --------------------------------------------------------------------------------------------------------------
# truth recovery (synthetic only)
# --------------------------------------------------------------------------------------------------------------
def wquantile(v, w, q):
    o = np.argsort(v)
    cw = np.cumsum(w[o])
    return float(v[o][np.searchsorted(cw, q * cw[-1])])


def recovery(d, truth, db_path):
    import synth_db
    from build_dataset import fine_edges

    grid = np.array(d["meta"]["curveGrid"], float)
    if not np.allclose(grid, np.array(truth["curveGrid"]), rtol=1e-3):
        print("WARNING: curveGrid differs from truth grid; truth is re-evaluated on the dataset grid")
    dq = np.array(truth["dQuantiles"])

    def tmarg(par, m):
        e = synth_db.true_eta(par, np.asarray(m, float))
        return (1 / (1 + np.exp(-(e[..., None] + dq[None, :])))).mean(-1)

    tpar = {c["id"]: c for c in truth["champions"]}
    gx = np.log10(grid)
    # bin index of each grid point (for density weights)
    edges_b = [b["lo"] for b in d["meta"]["bins"][1:]]
    gbin = np.searchsorted(np.array(edges_b), grid, side="right")   # 1..9
    gbin_cnt = np.bincount(gbin, minlength=10)

    # global mastery distribution for low/high truth
    glob_m = None
    if db_path and os.path.exists(db_path):
        from urllib.parse import quote
        con = sqlite3.connect("file:" + quote(os.path.abspath(db_path).replace("\\", "/"), safe="/:") + "?mode=ro",
                              uri=True)
        glob_m = np.array([r[0] for r in con.execute("SELECT mastery_points FROM samples")], dtype=np.int64)
        con.close()
        e = fine_edges()
        kb = np.searchsorted(e, glob_m, side="right") - 1
        K = kb.max() + 1
        Nk = np.bincount(kb, minlength=K).astype(float)
        xs = np.bincount(kb, weights=np.log10(np.maximum(glob_m, 1000)), minlength=K)
        mk = 10 ** (xs / np.maximum(Nk, 1))
        mk[0] = 0
        lo_e = e[:K]
        hi_e = np.append(e[1:], e[-1] * 10)[:K]
        in_low = (lo_e >= 0) & (hi_e <= 30000)
        in_high = lo_e >= 200000

    errs, ws, cover, tiers = [], [], [], []
    fg_err, fg_cov, fg_w = [], [], []
    rng_rows = []
    wig_model, wig_truth = [], []
    for c in d["champions"]:
        if c["n"] == 0 or c["id"] not in tpar:
            continue
        par = tpar[c["id"]]
        t = tmarg(par, grid)
        wr = np.array([p["wr"] for p in c["curve"]])
        lo = np.array([p["lo"] for p in c["curve"]])
        hi = np.array([p["hi"] for p in c["curve"]])
        nb = np.array([b["n"] for b in c["bins"]], float)
        w = nb[gbin] / np.maximum(gbin_cnt[gbin], 1)
        errs.append(np.abs(wr - t))
        ws.append(w)
        cover.append(((lo - 1e-4 <= t) & (t <= hi + 1e-4)).astype(float))
        tiers.append(np.full(grid.size, {"high": 2, "medium": 1, "low": 0}[c["confidence"]]))
        lt = np.log(t / (1 - t))
        lw = np.log(wr / (1 - wr))
        wig_model.append(np.abs(np.diff(lw, 2)).sum())
        wig_truth.append(np.abs(np.diff(lt, 2)).sum())
        fg = c["firstGame"]
        if fg["wr"] is not None:
            tf = float(tmarg(par, np.array([0.0]))[0])
            fg_err.append(abs(fg["wr"] - tf))
            fg_cov.append(float(fg["lo95"] - 1e-4 <= tf <= fg["hi95"] + 1e-4))
            fg_w.append(c["n"])
        if glob_m is not None:
            tk = tmarg(par, mk)
            tl = float((Nk * in_low) @ tk / (Nk * in_low).sum())
            th = float((Nk * in_high) @ tk / (Nk * in_high).sum())
            rng_rows.append((c["n"], c["low"]["wr"], c["low"]["lo95"], c["low"]["hi95"], tl,
                             c["high"]["wr"], c["high"]["lo95"], c["high"]["hi95"], th, c["delta"], th - tl,
                             c["confidence"]))
    E, W, CV, T = (np.concatenate(a) for a in (errs, ws, cover, tiers))
    print("\n== truth recovery (curve.wr vs true marginal curve, weights = champion data density) ==")
    print(f"  all     : median |err| {wquantile(E, W, 0.5):.4f}  p90 {wquantile(E, W, 0.9):.4f}  "
          f"coverage(weighted) {np.sum(W * CV) / W.sum():.3f}  coverage(unweighted grid) {CV.mean():.3f}")
    for tier, name in ((2, "high"), (1, "medium"), (0, "low")):
        s = T == tier
        if s.any() and W[s].sum() > 0:
            print(f"  {name:8s}: median |err| {wquantile(E[s], W[s], 0.5):.4f}  p90 {wquantile(E[s], W[s], 0.9):.4f}"
                  f"  coverage {np.sum(W[s] * CV[s]) / W[s].sum():.3f}  ({int(s.sum() / grid.size)} champs)")
    if fg_err:
        fe = np.array(fg_err)
        print(f"  firstGame: median |err| {np.median(fe):.4f}  p90 {np.quantile(fe, 0.9):.4f}  "
              f"coverage {np.mean(fg_cov):.3f}")
    wm, wt = np.array(wig_model), np.array(wig_truth)
    print(f"  wiggliness (sum |2nd diff| of logit curve): model median {np.median(wm):.3f} vs truth "
          f"{np.median(wt):.3f}; max model {wm.max():.3f} vs truth max {wt.max():.3f}")
    if rng_rows:
        R = np.array([r[:11] for r in rng_rows], float)
        le, he, de = np.abs(R[:, 1] - R[:, 4]), np.abs(R[:, 5] - R[:, 8]), np.abs(R[:, 9] - R[:, 10])
        lc = np.mean((R[:, 2] <= R[:, 4] + 1e-4) & (R[:, 4] <= R[:, 3] + 1e-4))
        hc = np.mean((R[:, 6] <= R[:, 8] + 1e-4) & (R[:, 8] <= R[:, 7] + 1e-4))
        print(f"  low.wr   : median |err| {np.median(le):.4f}  p90 {np.quantile(le, .9):.4f}  coverage {lc:.3f}")
        print(f"  high.wr  : median |err| {np.median(he):.4f}  p90 {np.quantile(he, .9):.4f}  coverage {hc:.3f}")
        print(f"  delta    : median |err| {np.median(de):.4f}  p90 {np.quantile(de, .9):.4f}   "
              f"true delta range {R[:, 10].min():.3f}..{R[:, 10].max():.3f}, est {R[:, 9].min():.3f}.."
              f"{R[:, 9].max():.3f}; corr(est, true) {np.corrcoef(R[:, 9], R[:, 10])[0, 1]:.3f}")
        print(f"  corr(low.wr est,true) {np.corrcoef(R[:, 1], R[:, 4])[0, 1]:.3f}   "
              f"corr(high.wr est,true) {np.corrcoef(R[:, 5], R[:, 8])[0, 1]:.3f}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", default=os.path.join(ROOT, "web", "public", "data", "mastery.json"))
    ap.add_argument("--truth", default=os.path.join(ROOT, "data", "synth_truth.json"))
    ap.add_argument("--db", default=os.path.join(ROOT, "data", "synth.sqlite"))
    args = ap.parse_args()

    def no_nan(s):
        raise ValueError(f"non-JSON constant {s}")

    with open(args.json, encoding="utf-8") as f:
        d = json.load(f, parse_constant=no_nan)
    size = os.path.getsize(args.json)
    ck = Checker()
    ddc = None
    try:
        import ddragon
        cache = os.path.join(ddragon.CACHE_DIR, f"champion_{d['meta']['ddragonVersion']}.json")
        if os.path.exists(cache):
            _, ddc = ddragon.champions()
    except Exception as e:  # pragma: no cover
        ck.warn("ddragon", f"could not load champion list: {e}")
    check_contract(d, ck, ddc)
    if size > 2_000_000:
        ck.warn("$", f"file is {size / 1e6:.2f} MB (> 2 MB target)")
    print(f"{args.json}: {size / 1e6:.2f} MB, {len(d.get('champions', []))} champions, "
          f"{d['meta'].get('samples')} samples, synthetic={d['meta'].get('synthetic')}")
    for w in ck.warnings[:20]:
        print("  warning:", w)
    for e in ck.errors[:50]:
        print("  ERROR:", e)
    print(f"contract: {'OK' if not ck.errors else f'{len(ck.errors)} errors'}"
          f"{f', {len(ck.warnings)} warnings' if ck.warnings else ''}")
    if d["meta"].get("synthetic") and os.path.exists(args.truth):
        with open(args.truth, encoding="utf-8") as f:
            truth = json.load(f)
        recovery(d, truth, args.db)
    sys.exit(1 if ck.errors else 0)


if __name__ == "__main__":
    main()
