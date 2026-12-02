import type { Champion, Meta } from '../types';
import { fmtMastery } from './format';
import { hasData } from './champ';

export type MetricId = 'pickup' | 'mastered' | 'payoff' | 'first' | 'overall';

export interface MetricValue {
  value: number | null;
  lo: number | null;
  hi: number | null;
  n: number;
}

export interface MetricDef {
  id: MetricId;
  label: string;
  /** true → value is a difference (format as pp, colour around 0) */
  isDelta: boolean;
  describe: (meta: Meta) => string;
  get: (c: Champion) => MetricValue;
}

export function wilson(wins: number, n: number, z = 1.96): [number, number] | null {
  if (!(n > 0)) return null;
  const p = wins / n;
  const d = 1 + (z * z) / n;
  const centre = (p + (z * z) / (2 * n)) / d;
  const half = (z * Math.sqrt((p * (1 - p)) / n + (z * z) / (4 * n * n))) / d;
  return [centre - half, centre + half];
}

export const rangeLabel = (lo: number, hi: number | null) =>
  hi === null ? `${fmtMastery(lo)}+` : lo <= 0 ? `< ${fmtMastery(hi)}` : `${fmtMastery(lo)}–${fmtMastery(hi)}`;

export const lowLabel = (meta: Meta) => rangeLabel(meta.lowRange.lo, meta.lowRange.hi);
export const highLabel = (meta: Meta) => rangeLabel(meta.highRange.lo, meta.highRange.hi);

const num = (v: number | null | undefined): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);

export const METRICS: MetricDef[] = [
  {
    id: 'pickup',
    label: 'Pick-up',
    isDelta: false,
    describe: (m) => `Win rate of players with ${lowLabel(m)} mastery on the champion — how well it performs in new hands.`,
    get: (c) => ({ value: num(c.low?.wr), lo: num(c.low?.lo95), hi: num(c.low?.hi95), n: c.low?.n ?? 0 }),
  },
  {
    id: 'mastered',
    label: 'Mastered',
    isDelta: false,
    describe: (m) => `Win rate of players with ${highLabel(m)} mastery — the champion's ceiling once it's learned.`,
    get: (c) => ({ value: num(c.high?.wr), lo: num(c.high?.lo95), hi: num(c.high?.hi95), n: c.high?.n ?? 0 }),
  },
  {
    id: 'payoff',
    label: 'Payoff',
    isDelta: true,
    describe: (m) =>
      `How many points of win rate mastery adds: ${highLabel(m)} win rate minus ${lowLabel(m)} win rate.`,
    get: (c) => ({ value: num(c.delta), lo: null, hi: null, n: (c.low?.n ?? 0) + (c.high?.n ?? 0) }),
  },
  {
    id: 'first',
    label: 'First game',
    isDelta: false,
    describe: () => `Win rate in a player's genuine first game on the champion (0 mastery before the game started).`,
    get: (c) => ({
      value: num(c.firstGame?.wr),
      lo: num(c.firstGame?.lo95),
      hi: num(c.firstGame?.hi95),
      n: c.firstGame?.n ?? 0,
    }),
  },
  {
    id: 'overall',
    label: 'Overall',
    isDelta: false,
    describe: () => `Raw win rate across all games at every mastery level.`,
    get: (c) => {
      if (!hasData(c)) return { value: null, lo: null, hi: null, n: 0 };
      const ci = wilson(c.wins, c.n);
      return { value: num(c.wr), lo: ci?.[0] ?? null, hi: ci?.[1] ?? null, n: c.n };
    },
  },
];

export const METRIC_BY_ID: Record<MetricId, MetricDef> = Object.fromEntries(METRICS.map((m) => [m.id, m])) as Record<
  MetricId,
  MetricDef
>;

export const isMetricId = (v: string | null): v is MetricId =>
  v === 'pickup' || v === 'mastered' || v === 'payoff' || v === 'first' || v === 'overall';

// ---- Tiers ---------------------------------------------------------------------------------------

export type TierId = 'S' | 'A' | 'B' | 'C' | 'D' | 'F';

export const TIERS: { id: TierId; color: string; upTo: number }[] = [
  { id: 'S', color: '#ff7f7f', upTo: 0.08 },
  { id: 'A', color: '#ffbf7f', upTo: 0.25 },
  { id: 'B', color: '#ffdf80', upTo: 0.5 },
  { id: 'C', color: '#bfff7f', upTo: 0.75 },
  { id: 'D', color: '#7fbfff', upTo: 0.92 },
  { id: 'F', color: '#bf7fff', upTo: 1 },
];

export interface Ranked {
  champ: Champion;
  v: MetricValue;
  rank: number; // 1-based within the filtered set
}

export interface TierRow {
  tier: (typeof TIERS)[number];
  items: Ranked[];
}

/** Rank champions by value (desc) and cut into S..F by percentile. Low-confidence champions sort last in a tier. */
export function buildTiers(champs: Champion[], metric: MetricDef): { rows: TierRow[]; missing: Champion[] } {
  const scored: Ranked[] = [];
  const missing: Champion[] = [];
  for (const c of champs) {
    const v = metric.get(c);
    if (v.value === null || !hasData(c)) missing.push(c);
    else scored.push({ champ: c, v, rank: 0 });
  }
  scored.sort((a, b) => (b.v.value ?? 0) - (a.v.value ?? 0));
  scored.forEach((s, i) => (s.rank = i + 1));
  const N = scored.length;
  const rows: TierRow[] = TIERS.map((tier) => ({ tier, items: [] }));
  scored.forEach((s, i) => {
    const p = (i + 0.5) / N;
    const idx = TIERS.findIndex((t) => p <= t.upTo);
    rows[idx === -1 ? TIERS.length - 1 : idx]!.items.push(s);
  });
  for (const r of rows) {
    r.items.sort((a, b) => {
      const la = a.champ.confidence === 'low' ? 1 : 0;
      const lb = b.champ.confidence === 'low' ? 1 : 0;
      return la - lb || (b.v.value ?? 0) - (a.v.value ?? 0);
    });
  }
  missing.sort((a, b) => a.name.localeCompare(b.name));
  return { rows, missing };
}
