// Dataset JSON contract — copied verbatim from SPEC.md §3 (binding).
// All win rates are fractions (0.512), not percents.

export interface Dataset {
  meta: {
    generatedAt: string; // ISO timestamp
    synthetic: boolean; // true for the fake/dev dataset
    queue: string; // "Ranked Solo/Duo"
    games: number; // distinct finished games used
    samples: number; // participant rows used (≈ games*10)
    firstGameAt: string;
    lastGameAt: string; // ISO dates of the oldest / newest game used
    patches: { patch: string; games: number }[]; // "16.23" (major.minor of gameVersion), most games first
    platforms: { platform: string; games: number }[];
    tiers: { tier: string; games: number }[]; // from tier_hint, 'UNKNOWN' allowed
    ddragonVersion: string; // e.g. "16.23.1" for icon URLs
    bins: { lo: number; hi: number | null; label: string }[]; // mastery bins, see §3.1
    lowRange: { lo: number; hi: number }; // definition of "low mastery"  (default lo 0,      hi 30000)
    highRange: { lo: number; hi: number | null }; // definition of "high mastery" (default lo 200000, hi null)
    curveGrid: number[]; // mastery values (points) where every curve is evaluated, log-spaced 1000..2_000_000
    method: string; // one-paragraph human description of the model for the About page
  };
  global: CurveBlock; // all champions pooled
  champions: Champion[]; // every champion in Data Dragon, even with tiny samples
}

export interface BinStat {
  // index-aligned with meta.bins
  n: number;
  wins: number;
  wr: number | null; // raw wins/n (null if n == 0)
  lo95: number | null;
  hi95: number | null; // Wilson 95% interval of the raw rate
  wrAdj: number | null; // shrunk / model-based estimate (always present when the champ has any data)
}

export interface RangeStat {
  // a summary over a mastery range (first game, low, high)
  n: number; // raw sample count in the range
  wrRaw: number | null; // raw win rate in the range
  wr: number | null; // model-based (smoothed + partially pooled) estimate — USE THIS for rankings
  lo95: number | null;
  hi95: number | null; // interval for `wr`
}

export interface CurvePoint {
  wr: number;
  lo: number;
  hi: number;
}

export interface CurveBlock {
  n: number;
  wins: number;
  wr: number;
  bins: BinStat[];
  curve: CurvePoint[]; // index-aligned with meta.curveGrid (model fit + 95% band)
  firstGame: RangeStat; // mastery == 0
  low: RangeStat; // mastery in lowRange (includes first games)
  high: RangeStat; // mastery in highRange
}

export type Role = 'TOP' | 'JUNGLE' | 'MIDDLE' | 'BOTTOM' | 'UTILITY';

export interface Champion extends CurveBlock {
  id: number; // numeric champion key (e.g. 266)
  key: string; // Data Dragon id, used in URLs and icon file names (e.g. "MonkeyKing")
  name: string; // display name ("Wukong")
  title: string; // "the Monkey King"
  tags: string[]; // ["Fighter","Tank"]
  pickRate: number; // n / meta.games
  banRate: number; // games where banned / meta.games
  roles: { role: Role; share: number }[]; // share >= 0.05, sorted desc
  medianMastery: number; // median pre-game mastery points of people playing it
  delta: number | null; // high.wr - low.wr  ("mastery payoff", fraction)
  breakeven: number | null; // smallest curveGrid mastery where curve.wr >= 0.5;
  // 0 = already >= 50% at the lowest grid point; null = never reaches 50%
  confidence: 'high' | 'medium' | 'low'; // by n (e.g. >= 8000 / >= 2000 / below) — tune in analysis
}

export type Meta = Dataset['meta'];
export type MasteryBin = Meta['bins'][number];
