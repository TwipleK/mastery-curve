"""Build web/public/data/mastery.json from the crawl database (SPEC §3).

    .venv/Scripts/python analysis/build_dataset.py [--db data/crawl.sqlite] [--out web/public/data/mastery.json]
                                                   [--synthetic] [--cv]

Reads only through the `samples` view (+ `games`/`bans` for ban counts). Pipeline:
  1. aggregate samples into (champion x fine mastery bucket) binomial counts (bucket 0 = first game, m == 0;
     ~150 log-spaced buckets on x = log10(max(m, 1000)); bucket edges include all bin edges);
  2. global pooled curve: penalised logistic P-spline in x + first-game indicator;
     smoothing parameter chosen by Laplace-approximate marginal likelihood;
  3. "typical within-champion shape": same spline + first-game term fitted jointly with a free offset per champion
     (removes between-champion confounding from the pooled shape); used as the pooling target;
  4. per champion: logit p = shape(x) + a_c + f_c*[m==0] + B(x) b_c with penalty
     lam_d*|D2 b|^2 + lam_r*|b|^2 + lam_f*f^2 + lam_a*a^2 (lam_a weak, fixed);
     (lam_d, lam_r, lam_f) chosen once for all champions by maximising the summed Laplace marginal likelihood
     (empirical Bayes); --cv additionally reports 5-fold (by game) held-out log-likelihood around the optimum;
  5. 95% bands from the penalised Hessian (Laplace posterior) covariance, delta method for range averages.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import sqlite3
import sys
import time
import urllib.parse

import numpy as np
from scipy.interpolate import BSpline
from scipy.optimize import minimize

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ddragon  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DB = os.path.join("data", "crawl.sqlite")
DEFAULT_OUT = os.path.join("web", "public", "data", "mastery.json")

BINS = [(0, 0, "First game"), (1, 5000, "<5k"), (5000, 15000, "5k–15k"), (15000, 30000, "15k–30k"),
        (30000, 60000, "30k–60k"), (60000, 100000, "60k–100k"), (100000, 200000, "100k–200k"),
        (200000, 400000, "200k–400k"), (400000, 800000, "400k–800k"), (800000, None, "800k+")]
LOW_RANGE = (0, 30000)
HIGH_RANGE = (200000, None)
ROLES = ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"]
Z95 = 1.959964
X_MIN = 3.0                 # log10(1000)
GRID_MAX = 2_000_000
N_GRID = 60
N_SEG = 12                  # cubic B-splines -> N_SEG + 3 = 15 basis functions
FINE_STEP = 0.025           # decades per fine bucket
LAM_A = 1.0                 # weak ridge on champion offset (prior sd 1 logit) - only matters for n ~ 0
CONF_HIGH, CONF_MED = 8000, 2000
# Search box for (lam_d, lam_r, lam_f) in natural-log units: lam_d 0.1..1e6, lam_r 1..1e4, lam_f 1..1e4
# (lam_f >= 1 / lam_r >= 1 = prior sd <= 1 logit; keeps tiny datasets from producing absurd first-game terms).
LOG_LO = np.log([1e-1, 1.0, 1.0])
LOG_HI = np.log([1e6, 1e4, 1e4])
# Below this many samples the marginal likelihood is too flat to pick penalties reliably; use defaults
# (values selected on the 580k-sample synthetic set, where ML and 5-fold CV agree).
MIN_SAMPLES_FOR_SELECTION = 20000
DEFAULT_LAMS = (650.0, 75.0, 135.0)
LAST: dict = {}             # intermediate objects of the last build (for diagnostics / experiments)

METHOD = (
    "Every game in the dataset was sampled while it was being played, so each player's champion mastery is the value "
    "from before that game (a player with no mastery at all is on their genuine first game). For each champion we fit "
    "a smooth win-rate curve against the logarithm of mastery points (everything below 1,000 points is treated as "
    "1,000), plus a separate adjustment for first games. The curve is a flexible spline that is deliberately kept "
    "smooth, and each champion's curve is pulled towards the typical learning curve shared by all champions: a "
    "champion with lots of games gets a curve shaped by its own data, while a rarely played champion keeps its own "
    "overall level but borrows the common shape instead of showing noise. How strongly curves are smoothed and pulled "
    "together is not hand-tuned; it is estimated once from the data for all champions. Shaded bands are 95% "
    "uncertainty intervals. The headline 'low' and 'high' mastery win rates average each champion's curve over the "
    "same mastery mix (that of all players in the range), so champions are compared like for like even if their "
    "players have very different mastery. Raw win rates per mastery bracket are shown alongside for transparency."
)


# ----------------------------------------------------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------------------------------------------------
def sigmoid(z):
    return 1.0 / (1.0 + np.exp(-z))


def logit(p):
    return np.log(p) - np.log1p(-p)


def wilson(w, n, z=Z95):
    if n <= 0:
        return None, None
    p = w / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return max(0.0, c - h), min(1.0, c + h)


def r4(v):
    if v is None:
        return None
    v = float(v)
    if not math.isfinite(v):
        return None
    return round(v, 4)


def iso(ms):
    if ms is None:
        return None
    return dt.datetime.fromtimestamp(ms / 1000, tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Basis:
    """Cubic B-spline basis on [X_MIN, x_hi] with equally spaced knots, plus 2nd-order difference penalty."""

    def __init__(self, x_hi, nseg=N_SEG, deg=3):
        self.lo, self.hi, self.deg = X_MIN, x_hi, deg
        h = (x_hi - X_MIN) / nseg
        self.t = X_MIN + h * np.arange(-deg, nseg + deg + 1)
        self.p = nseg + deg
        D = np.diff(np.eye(self.p), n=2, axis=0)
        self.DtD = D.T @ D
        self.DtD_eig = np.clip(np.linalg.eigvalsh(self.DtD), 0, None)

    def __call__(self, x):
        x = np.clip(np.asarray(x, float), self.lo, self.hi - 1e-9)
        return BSpline.design_matrix(x, self.t, self.deg).toarray()


# ----------------------------------------------------------------------------------------------------------------
# data loading + aggregation
# ----------------------------------------------------------------------------------------------------------------
def load(db_path):
    uri = "file:" + urllib.parse.quote(os.path.abspath(db_path).replace("\\", "/"), safe="/:") + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.execute("PRAGMA query_only=1")

    def pc(col):  # integer code of a platform string (first 4 chars) - avoids materialising millions of str objects
        return "(" + " + ".join(f"COALESCE(unicode(substr({col},{i + 1},1)),0)*{256 ** (3 - i)}" for i in range(4)) + ")"

    pos_case = " ".join(f"WHEN '{r}' THEN {i}" for i, r in enumerate(ROLES))
    # 1) samples (numeric columns only)
    rows = con.execute(
        f"SELECT champion_id, COALESCE(mastery_points, -1), win, CASE position {pos_case} ELSE 5 END, game_id, "
        f"{pc('platform')} FROM samples").fetchall()
    A = np.array(rows, dtype=np.int64).reshape(-1, 6)
    del rows
    A = A[A[:, 1] >= 0]          # mastery_points must be known (NULL would be a crawler bug)
    # 2) game metadata for counts (finished ranked games), 3) bans - matched to the games used, in numpy
    g_rows = con.execute(
        f"SELECT {pc('platform')}, platform, game_id, game_start, game_version, tier_hint FROM games "
        f"WHERE status = 'done' AND queue_id = 420").fetchall()
    B = np.array(con.execute(f"SELECT {pc('platform')}, game_id, champion_id FROM bans WHERE champion_id >= 0")
                 .fetchall(), dtype=np.int64).reshape(-1, 3)
    con.close()
    g_pc = np.array([r[0] for r in g_rows], dtype=np.int64)
    g_id = np.array([r[2] for r in g_rows], dtype=np.int64)
    codes = np.unique(np.concatenate([A[:, 5], g_pc, B[:, 0]]))

    def gkey(p, g):
        return (np.searchsorted(codes, p).astype(np.int64) << 44) | g

    s_key = gkey(A[:, 5], A[:, 4])
    used = np.unique(s_key)
    g_key = gkey(g_pc, g_id)
    sel = np.flatnonzero(np.isin(g_key, used))
    games = [(g_rows[i][1], g_rows[i][2], g_rows[i][3], g_rows[i][4], g_rows[i][5]) for i in sel]
    b_key = gkey(B[:, 0], B[:, 1])
    bm = np.isin(b_key, used)
    pairs = np.unique(np.column_stack([b_key[bm], B[bm, 2]]), axis=0) if bm.any() else np.zeros((0, 2), np.int64)
    bc_ids, bc_n = np.unique(pairs[:, 1], return_counts=True)
    bans = {int(c): int(n) for c, n in zip(bc_ids, bc_n)}
    S = {"champ": A[:, 0], "m": A[:, 1], "win": A[:, 2], "pos": A[:, 3], "gid": A[:, 4],
         "plat": np.searchsorted(codes, A[:, 5]).astype(np.int64)}
    return S, games, bans


def fine_edges():
    log_edges = 10 ** np.arange(X_MIN, 7.5 + 1e-9, FINE_STEP)
    e = np.concatenate([[0, 1], np.round(log_edges), [b[0] for b in BINS[1:]]])
    e = np.unique(e.astype(np.int64))
    return e  # bucket k = [e[k], e[k+1]); bucket 0 = {0}; bucket 1 = [1, 1000)


# ----------------------------------------------------------------------------------------------------------------
# penalised logistic fits on aggregated binomial data
# ----------------------------------------------------------------------------------------------------------------
def fit_pooled(Z, y, n, P, off=None, theta=None, iters=50, tol=1e-8):
    """Single penalised binomial GLM: maximise sum y*eta - n*log(1+e^eta) - 0.5 theta'P theta."""
    q = Z.shape[1]
    th = np.zeros(q) if theta is None or not np.all(np.isfinite(theta)) else theta.copy()
    off = 0.0 if off is None else off
    for _ in range(iters):
        eta = off + Z @ th
        p = sigmoid(eta)
        g = Z.T @ (y - n * p) - P @ th
        H = (Z * (n * p * (1 - p))[:, None]).T @ Z + P
        step = np.linalg.solve(H, g)
        step *= 5.0 / max(5.0, float(np.max(np.abs(step))))      # damp huge steps (separation in sparse data)
        th += step
        if np.max(np.abs(step)) < tol:
            break
    eta = off + Z @ th
    p = sigmoid(eta)
    H = (Z * (n * p * (1 - p))[:, None]).T @ Z + P
    ll = float(np.sum(y * eta - n * np.logaddexp(0, eta)))
    return th, H, ll


def fit_batch(Z, off, Y, N, P, theta=None, iters=60, tol=1e-7):
    """Batched penalised binomial GLMs, one per row of Y/N (champions), sharing design Z (K x q) and penalty P.
    off: (C, K) or (K,) offset. Returns theta (C,q), H (C,q,q), loglik (C,)."""
    C, K = Y.shape
    q = Z.shape[1]
    th = np.zeros((C, q)) if theta is None else theta.copy()
    for _ in range(iters):
        eta = off + th @ Z.T
        p = sigmoid(eta)
        W = N * p * (1 - p)
        g = (Y - N * p) @ Z - th @ P.T
        H = np.einsum("ck,kq,kr->cqr", W, Z, Z, optimize=True) + P[None]
        step = np.linalg.solve(H, g[..., None])[..., 0]
        # damp huge steps (separation in tiny cells)
        mx = np.max(np.abs(step), axis=1, keepdims=True)
        step = step * (5.0 / np.maximum(mx, 5.0))
        th += step
        if np.max(np.abs(step)) < tol:
            break
    eta = off + th @ Z.T
    p = sigmoid(eta)
    W = N * p * (1 - p)
    H = np.einsum("ck,kq,kr->cqr", W, Z, Z, optimize=True) + P[None]
    ll = np.sum(Y * eta - N * np.logaddexp(0, eta), axis=1)
    return th, H, ll


class Model:
    def __init__(self, basis: Basis, xk, fgk):
        self.B = basis
        self.Bk = basis(xk)                      # K x p
        self.fgk = fgk.astype(float)             # K
        self.K, self.p = self.Bk.shape

    # ---- global pooled curve ----
    def global_P(self, lam):
        q = self.p + 1
        P = np.zeros((q, q))
        P[:self.p, :self.p] = lam * self.B.DtD + 1e-4 * np.eye(self.p)
        P[-1, -1] = 1.0          # weak ridge on the first-game term (prior sd 1 logit; avoids separation)
        return P

    def fit_global(self, y, n):
        Z = np.column_stack([self.Bk, self.fgk])
        rank = self.p - 2

        keep = {}

        def neg_ml(loglam):
            loglam = float(np.clip(loglam, -2.0, 16.0))
            lam = math.exp(loglam)
            P = self.global_P(lam)
            th, H, ll = fit_pooled(Z, y, n, P, theta=keep.get("th"))
            keep["th"] = th
            sign, logdet = np.linalg.slogdet(H)
            return -(ll - 0.5 * th @ P @ th + 0.5 * rank * loglam - 0.5 * logdet)

        grid = np.arange(-2, 14.01, 1.0)
        vals = [neg_ml(g) for g in grid]
        g0 = grid[int(np.argmin(vals))]
        res = minimize(lambda v: neg_ml(v[0]), [g0], method="Nelder-Mead",
                       options={"xatol": 0.05, "fatol": 1e-4, "maxiter": 60})
        lam = float(math.exp(np.clip(res.x[0], -2.0, 16.0)))
        P = self.global_P(lam)
        th, H, ll = fit_pooled(Z, y, n, P)
        return {"lam": lam, "theta": th, "V": np.linalg.inv(H)}

    # ---- within-champion shape (spline + first-game term + free champion offsets) ----
    def fit_shape(self, Y, N, lam):
        C = Y.shape[0]
        Z = np.column_stack([self.Bk, self.fgk])
        q = self.p + 1
        P = self.global_P(lam)
        Pa = LAM_A
        beta = np.zeros(q)
        a = np.zeros(C)
        for _ in range(60):
            eta = (Z @ beta)[None, :] + a[:, None]
            pr = sigmoid(eta)
            W = N * pr * (1 - pr)
            R = Y - N * pr
            g_b = Z.T @ R.sum(0) - P @ beta
            g_a = R.sum(1) - Pa * a
            H_bb = (Z * W.sum(0)[:, None]).T @ Z + P
            H_ab = W @ Z                                 # C x q
            H_aa = W.sum(1) + Pa                         # C
            # Schur complement on the diagonal a-block
            S = H_bb - (H_ab / H_aa[:, None]).T @ H_ab
            rhs = g_b - H_ab.T @ (g_a / H_aa)
            d_b = np.linalg.solve(S, rhs)
            d_a = (g_a - H_ab @ d_b) / H_aa
            damp = 5.0 / max(5.0, float(np.max(np.abs(d_b))), float(np.max(np.abs(d_a))))
            d_b, d_a = d_b * damp, d_a * damp
            beta += d_b
            a += d_a
            if max(np.max(np.abs(d_b)), np.max(np.abs(d_a))) < 1e-8:
                break
        return beta, a

    # ---- champion deviations ----
    def champ_design(self):
        return np.column_stack([np.ones(self.K), self.fgk, self.Bk])

    def champ_P(self, lam_d, lam_r, lam_f, lam_a=LAM_A):
        q = self.p + 2
        P = np.zeros((q, q))
        P[0, 0] = lam_a
        P[1, 1] = lam_f
        P[2:, 2:] = lam_d * self.B.DtD + lam_r * np.eye(self.p)
        return P

    def champ_logdetP(self, lam_d, lam_r, lam_f, lam_a=LAM_A):
        return math.log(lam_a) + math.log(lam_f) + float(np.sum(np.log(lam_d * self.B.DtD_eig + lam_r)))

    def fit_champs(self, off, Y, N, lams, theta=None):
        Z = self.champ_design()
        P = self.champ_P(*lams)
        return fit_batch(Z, off, Y, N, P, theta=theta)

    def select_lams(self, off, Y, N, log=print):
        Z = self.champ_design()
        state = {"th": None}

        def neg_ml(v):
            v = np.clip(v, LOG_LO, LOG_HI)
            lams = tuple(np.exp(v))
            P = self.champ_P(*lams)
            th, H, ll = fit_batch(Z, off, Y, N, P, theta=state["th"])
            state["th"] = th
            _, logdetH = np.linalg.slogdet(H)
            quad = np.einsum("cq,qr,cr->c", th, P, th)
            ml = np.sum(ll - 0.5 * quad - 0.5 * logdetH) + 0.5 * Y.shape[0] * self.champ_logdetP(*lams)
            return -ml

        # The surface is flat along a ridge (smoothness vs. ridge trade off), so a local search from a single start
        # can stop early: coarse log10-grid first (natural log internally), then Nelder-Mead from the best point.
        ln10 = math.log(10)
        best = None
        for lf in (0.0, 1.0, 2.0, 3.0, 4.0):
            for ld in (-1.0, 0.0, 1.0, 2.0, 3.0, 4.0, 5.0):
                for lr in (0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5):
                    v0 = np.array([ld, lr, lf]) * ln10
                    val = neg_ml(v0)
                    if best is None or val < best[0]:
                        best = (val, v0)
        res = minimize(neg_ml, best[1], method="Nelder-Mead",
                       options={"xatol": 0.02, "fatol": 0.005, "maxiter": 400,
                                "initial_simplex": best[1] + np.vstack([np.zeros(3), np.eye(3) * ln10 * 0.5])})
        v = np.clip(res.x if res.fun <= best[0] else best[1], LOG_LO, LOG_HI)
        return tuple(float(x) for x in np.exp(v)), -float(min(res.fun, best[0]))


# ----------------------------------------------------------------------------------------------------------------
# main build
# ----------------------------------------------------------------------------------------------------------------
def build(db_path, out_path, synthetic, do_cv=False, log=print):
    t0 = time.time()
    S, games, bans = load(db_path)
    t_load = time.time() - t0
    ddv, champs = ddragon.champions()
    cid_to_idx = {c["id"]: i for i, c in enumerate(champs)}
    C = len(champs)

    n_samples = int(S["m"].size)
    edges = fine_edges()
    kb = np.searchsorted(edges, S["m"], side="right") - 1          # fine bucket per sample
    x_s = np.log10(np.maximum(S["m"], 1000))
    Kfull = edges.size
    # trim to the observed range (always keep up to the bucket containing GRID_MAX)
    k_grid = int(np.searchsorted(edges, GRID_MAX, side="right") - 1)
    K = int(max(k_grid, kb.max() if n_samples else 0)) + 1
    lo_e = edges[:K].astype(float)
    hi_e = np.append(edges[1:], edges[-1] * 10)[:K].astype(float)
    cnt_all = np.bincount(kb, minlength=K)[:K].astype(float)
    xsum = np.bincount(kb, weights=x_s, minlength=K)[:K]
    centre = np.log10(np.maximum(np.sqrt(np.maximum(lo_e, 1) * np.maximum(hi_e, 1)), 1000))
    xk = np.where(cnt_all > 0, xsum / np.maximum(cnt_all, 1), centre)
    xk[0] = X_MIN
    xk[1] = X_MIN
    fgk = np.zeros(K)
    fgk[0] = 1
    bin_of_k = np.array([max(i for i, b in enumerate(BINS) if lo_e[k] >= b[0]) for k in range(K)])
    bin_of_k[0] = 0
    in_low = (lo_e >= LOW_RANGE[0]) & (hi_e <= LOW_RANGE[1])
    in_high = lo_e >= HIGH_RANGE[0]

    # champion index per sample (unknown champions only count towards global)
    ci = np.array([cid_to_idx.get(int(c), -1) for c in S["champ"]], dtype=np.int64) if n_samples else \
        np.zeros(0, dtype=np.int64)
    known = ci >= 0
    Ng = cnt_all.copy()
    Yg = np.bincount(kb, weights=S["win"], minlength=K)[:K].astype(float)
    flat = ci[known] * K + kb[known]
    N = np.bincount(flat, minlength=C * K).reshape(C, K).astype(float)
    Y = np.bincount(flat, weights=S["win"][known], minlength=C * K).reshape(C, K).astype(float)

    # spline domain: [3, max(log10(2M), 99.9th pct of x)]; rarer extreme masteries use the boundary value
    x_hi = max(math.log10(GRID_MAX) + 0.01, float(np.quantile(x_s, 0.999)) + 0.01 if n_samples else 0)
    basis = Basis(x_hi)
    model = Model(basis, xk, fgk)
    grid = np.exp(np.linspace(math.log(1000), math.log(GRID_MAX), N_GRID))
    Bgrid = basis(np.log10(grid))
    t_agg = time.time() - t0 - t_load
    log(f"loaded {n_samples} samples in {t_load:.1f}s, aggregated into {C}x{K} cells ({t_agg:.1f}s)")

    have_data = n_samples > 0
    have_fg = Ng[0] > 0

    # ---------------- global pooled curve ----------------
    G = None
    if have_data:
        G = model.fit_global(Yg, Ng)
        log(f"global pooled curve: lambda = {G['lam']:.3g}")

    # ---------------- shape + champion fits ----------------
    lams = None
    lam_source = None
    TH = VC = None
    off_k = None
    shape_beta = None
    champ_n = N.sum(1)
    if have_data and champ_n.sum() > 0:
        shape_beta, a1 = model.fit_shape(Y, N, G["lam"])
        off_k = np.column_stack([model.Bk, fgk]) @ shape_beta          # K
        active = champ_n > 0
        if champ_n.sum() >= MIN_SAMPLES_FOR_SELECTION:
            lams, ml = model.select_lams(off_k, Y[active], N[active])
            lam_source = "marginal likelihood"
        else:
            lams, ml, lam_source = DEFAULT_LAMS, float("nan"), "defaults (too few samples to estimate)"
        log(f"champion penalties ({lam_source}): lam_d={lams[0]:.3g} lam_r={lams[1]:.3g} "
            f"lam_f={lams[2]:.3g} (lam_a={LAM_A})  logML={ml:.2f}")
        TH, H, _ = model.fit_champs(off_k, Y, N, lams)
        VC = np.linalg.inv(H)
        LAST.update(model=model, Y=Y, N=N, off_k=off_k, S=S, kb=kb, ci=ci, K=K, C=C, G=G, lams=lams,
                    shape_beta=shape_beta, champs=champs, grid=grid, Bgrid=Bgrid, xk=xk)
        if do_cv:
            cv_report(model, S, kb, ci, K, C, G["lam"], lams, log)

    # ---------------- assemble JSON ----------------
    Zk_g = np.column_stack([model.Bk, fgk])
    Zgrid_g = np.column_stack([Bgrid, np.zeros(N_GRID)])
    Zk_c = model.champ_design()
    Zgrid_c = np.column_stack([np.ones(N_GRID), np.zeros(N_GRID), Bgrid])
    off_grid = (np.column_stack([Bgrid, np.zeros(N_GRID)]) @ shape_beta) if shape_beta is not None else None
    wglob = Ng  # global mastery distribution over fine buckets

    def curve_from(eta, var):
        se = np.sqrt(np.maximum(var, 0))
        return [{"wr": r4(sigmoid(e)), "lo": r4(sigmoid(e - Z95 * s)), "hi": r4(sigmoid(e + Z95 * s))}
                for e, s in zip(eta, se)]

    def range_stat(mask, nk, yk, eta_k, Zk, V, raw_only=False, has=True):
        n = float(nk[mask].sum())
        out = {"n": int(n), "wrRaw": r4(yk[mask].sum() / n) if n > 0 else None, "wr": None, "lo95": None,
               "hi95": None}
        w = wglob * mask
        if raw_only or not has or eta_k is None or w.sum() <= 0:
            return out
        w = w / w.sum()
        p = sigmoid(eta_k)
        wr = float(w @ p)
        g = (w * p * (1 - p)) @ Zk
        var = float(g @ V @ g)
        # interval on the logit scale (keeps it inside (0,1))
        se_l = math.sqrt(max(var, 0)) / (wr * (1 - wr))
        lw = math.log(wr / (1 - wr))
        out.update(wr=r4(wr), lo95=r4(sigmoid(lw - Z95 * se_l)), hi95=r4(sigmoid(lw + Z95 * se_l)))
        return out

    def bins_block(nk, yk, eta_k):
        res = []
        for b in range(len(BINS)):
            mk = bin_of_k == b
            n = int(nk[mk].sum())
            w = int(yk[mk].sum())
            lo, hi = wilson(w, n)
            wadj = None
            if eta_k is not None and wglob[mk].sum() > 0:     # model estimate whenever the block has any data
                ww = wglob * mk
                wadj = float((ww / ww.sum()) @ sigmoid(eta_k))
            elif eta_k is not None and mk.any():               # bin outside the observed global range
                wadj = float(np.mean(sigmoid(eta_k[mk])))
            elif eta_k is not None:                            # bin beyond the trimmed bucket range
                wadj = float(sigmoid(eta_k[-1]))
            res.append({"n": n, "wins": w, "wr": r4(w / n) if n else None, "lo95": r4(lo), "hi95": r4(hi),
                        "wrAdj": r4(wadj)})
        return res

    def fg_stat(nk, yk, eta0, z0, V, has):
        n = float(nk[0])
        out = {"n": int(n), "wrRaw": r4(yk[0] / n) if n > 0 else None, "wr": None, "lo95": None, "hi95": None}
        if has and have_fg and eta0 is not None:
            se = math.sqrt(max(float(z0 @ V @ z0), 0))
            out.update(wr=r4(sigmoid(eta0)), lo95=r4(sigmoid(eta0 - Z95 * se)), hi95=r4(sigmoid(eta0 + Z95 * se)))
        return out

    # global block
    if have_data:
        eta_gk = Zk_g @ G["theta"]
        eta_gg = Zgrid_g @ G["theta"]
        var_gg = np.einsum("iq,qr,ir->i", Zgrid_g, G["V"], Zgrid_g)
        gcurve = curve_from(eta_gg, var_gg)
    else:
        eta_gk = None
        gcurve = [{"wr": None, "lo": None, "hi": None} for _ in range(N_GRID)]
    gn, gw = int(Ng.sum()), int(Yg.sum())
    global_block = {
        "n": gn, "wins": gw, "wr": r4(gw / gn) if gn else None,
        "bins": bins_block(Ng, Yg, eta_gk),
        "curve": gcurve,
        "firstGame": fg_stat(Ng, Yg, eta_gk[0] if have_data else None, Zk_g[0], G["V"] if have_data else None,
                             have_data),
        "low": range_stat(in_low, Ng, Yg, eta_gk, Zk_g, G["V"] if have_data else None, has=have_data),
        "high": range_stat(in_high, Ng, Yg, eta_gk, Zk_g, G["V"] if have_data else None, has=have_data),
    }

    n_games = len(games)
    pos_counts = np.zeros((C, 6))
    med_m = np.full(C, np.nan)
    if n_samples:
        np.add.at(pos_counts, (ci[known], S["pos"][known]), 1)
        order = np.lexsort((S["m"][known], ci[known]))
        cs, ms = ci[known][order], S["m"][known][order]
        starts = np.searchsorted(cs, np.arange(C))
        ends = np.searchsorted(cs, np.arange(C), side="right")
        for c in range(C):
            if ends[c] > starts[c]:
                med_m[c] = float(np.median(ms[starts[c]:ends[c]]))

    champ_out = []
    for c, ch in enumerate(champs):
        n_c, w_c = int(N[c].sum()), int(Y[c].sum())
        has = n_c > 0 and TH is not None
        if has:
            eta_k = off_k + Zk_c @ TH[c]
            eta_grid = off_grid + Zgrid_c @ TH[c]
            var_grid = np.einsum("iq,qr,ir->i", Zgrid_c, VC[c], Zgrid_c)
            curve = curve_from(eta_grid, var_grid)
            V = VC[c]
        else:
            eta_k, V = None, None
            curve = [dict(pt) for pt in gcurve]      # global fallback (no data for this champion)
        low = range_stat(in_low, N[c], Y[c], eta_k, Zk_c, V, has=has)
        high = range_stat(in_high, N[c], Y[c], eta_k, Zk_c, V, has=has)
        fg = fg_stat(N[c], Y[c], eta_k[0] if has else None, Zk_c[0], V, has)
        delta = r4(high["wr"] - low["wr"]) if (low["wr"] is not None and high["wr"] is not None) else None
        breakeven = None
        if has:
            wr_grid = [pt["wr"] for pt in curve]
            idx = next((i for i, v in enumerate(wr_grid) if v is not None and v >= 0.5), None)
            if idx is not None:
                breakeven = 0 if idx == 0 else int(round(grid[idx]))
        pc = pos_counts[c, :5]
        roles = []
        if pc.sum() > 0:
            sh = pc / pc.sum()
            roles = [{"role": ROLES[i], "share": r4(sh[i])} for i in np.argsort(-sh) if sh[i] >= 0.05]
        champ_out.append({
            "id": ch["id"], "key": ch["key"], "name": ch["name"], "title": ch["title"], "tags": ch["tags"],
            "n": n_c, "wins": w_c, "wr": r4(w_c / n_c) if n_c else None,
            "bins": bins_block(N[c], Y[c], eta_k),
            "curve": curve, "firstGame": fg, "low": low, "high": high,
            "pickRate": r4(n_c / n_games) if n_games else 0.0,
            "banRate": r4(bans.get(ch["id"], 0) / n_games) if n_games else 0.0,
            "roles": roles,
            "medianMastery": int(med_m[c]) if math.isfinite(med_m[c]) else None,
            "delta": delta, "breakeven": breakeven,
            "confidence": "high" if n_c >= CONF_HIGH else ("medium" if n_c >= CONF_MED else "low"),
        })

    # ---------------- meta ----------------
    def counter(vals):
        d = {}
        for v in vals:
            d[v] = d.get(v, 0) + 1
        return sorted(d.items(), key=lambda kv: (-kv[1], str(kv[0])))

    starts_ms = [g[2] for g in games if g[2]]
    patches = counter(".".join(g[3].split(".")[:2]) if g[3] else "unknown" for g in games)
    meta = {
        "generatedAt": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "synthetic": bool(synthetic),
        "queue": "Ranked Solo/Duo",
        "games": n_games,
        "samples": n_samples,
        "firstGameAt": iso(min(starts_ms)) if starts_ms else None,
        "lastGameAt": iso(max(starts_ms)) if starts_ms else None,
        "patches": [{"patch": p, "games": n} for p, n in patches],
        "platforms": [{"platform": p, "games": n} for p, n in counter(g[0] for g in games)],
        "tiers": [{"tier": t, "games": n} for t, n in counter((g[4] or "UNKNOWN") for g in games)],
        "ddragonVersion": ddv,
        "bins": [{"lo": lo, "hi": hi, "label": lab} for lo, hi, lab in BINS],
        "lowRange": {"lo": LOW_RANGE[0], "hi": LOW_RANGE[1]},
        "highRange": {"lo": HIGH_RANGE[0], "hi": HIGH_RANGE[1]},
        "curveGrid": [int(round(v)) for v in grid],
        "method": METHOD,
        "model": {
            "globalLambda": r4(G["lam"]) if G else None,
            "lambdaD": r4(lams[0]) if lams else None, "lambdaR": r4(lams[1]) if lams else None,
            "lambdaF": r4(lams[2]) if lams else None, "lambdaA": LAM_A,
            "basis": f"cubic B-splines, {basis.p} functions on x=log10(max(m,1000)) in [3, {basis.hi:.2f}]",
            "selection": (f"{lam_source}; Laplace-approximate marginal likelihood (empirical Bayes), "
                          "one set of penalties for all champions") if lam_source else None,
        },
    }
    data = {"meta": meta, "global": global_block, "champions": champ_out}
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    os.replace(tmp, out_path)
    log(f"wrote {out_path} ({os.path.getsize(out_path) / 1e6:.2f} MB): {n_games} games, {n_samples} samples, "
        f"{C} champions, synthetic={bool(synthetic)}  total {time.time() - t0:.1f}s")
    return data


def cv_report(model, S, kb, ci, K, C, lam_g, lams, log):
    """5-fold CV over games: held-out log-likelihood per sample for penalty multipliers around the ML choice."""
    fold = ((S["gid"] * 2654435761 + S["plat"] * 97) % 1000003) % 5
    known = ci >= 0
    flat = ci[known] * K + kb[known]
    f_k = fold[known]
    w_k = S["win"][known]
    Nf = np.stack([np.bincount(flat[f_k == f], minlength=C * K).reshape(C, K) for f in range(5)]).astype(float)
    Yf = np.stack([np.bincount(flat[f_k == f], weights=w_k[f_k == f], minlength=C * K).reshape(C, K)
                   for f in range(5)]).astype(float)
    mults = [0.1, 0.3, 1.0, 3.0, 10.0]
    Zf = np.column_stack([model.Bk, model.fgk])
    results = {}
    for f in range(5):
        Ntr, Ytr = Nf.sum(0) - Nf[f], Yf.sum(0) - Yf[f]
        beta, _ = model.fit_shape(Ytr, Ntr, lam_g)
        off = Zf @ beta
        for j, which in enumerate(("lam_d", "lam_r", "lam_f")):
            for mlt in mults:
                l = list(lams)
                l[j] *= mlt
                th, _, _ = model.fit_champs(off, Ytr, Ntr, tuple(l))
                eta = off + th @ model.champ_design().T
                ll = float(np.sum(Yf[f] * eta - Nf[f] * np.logaddexp(0, eta)))
                results[(which, mlt)] = results.get((which, mlt), 0.0) + ll
    ntot = Nf.sum()
    for which in ("lam_d", "lam_r", "lam_f"):
        row = "  ".join(f"x{m:g}: {results[(which, m)] / ntot:.6f}" for m in mults)
        log(f"CV held-out loglik/sample varying {which}: {row}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--synthetic", action="store_true", help="mark meta.synthetic (auto if db name contains 'synth')")
    ap.add_argument("--cv", action="store_true", help="also report 5-fold CV around the chosen penalties")
    args = ap.parse_args()
    db = args.db if os.path.isabs(args.db) or os.path.exists(args.db) else os.path.join(ROOT, args.db)
    out = args.out if os.path.isabs(args.out) else (args.out if os.path.exists(os.path.dirname(args.out) or ".")
                                                     else os.path.join(ROOT, args.out))
    if not os.path.exists(db):
        sys.exit(f"database not found: {db}")
    synthetic = args.synthetic or "synth" in os.path.basename(db).lower()
    build(db, out, synthetic, do_cv=args.cv)


if __name__ == "__main__":
    main()
