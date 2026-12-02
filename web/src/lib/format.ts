// Number formatting helpers. All inputs that may be missing accept null/undefined and return an em dash.

const DASH = '—';
const MINUS = '−';
const THIN = ' '; // narrow no-break space: thin, never wraps

const isNum = (v: number | null | undefined): v is number => typeof v === 'number' && Number.isFinite(v);

/** fmtPct(0.5123) → "51.2%" */
export function fmtPct(v: number | null | undefined, digits = 1): string {
  if (!isNum(v)) return DASH;
  return `${(v * 100).toFixed(digits)}%`;
}

/** Percent without the % sign (for interval ranges such as "49.8–52.7"). */
export function fmtPctNum(v: number | null | undefined, digits = 1): string {
  if (!isNum(v)) return DASH;
  return (v * 100).toFixed(digits);
}

/** fmtPP(0.031) → "+3.1 pp", fmtPP(-0.024) → "−2.4 pp" */
export function fmtPP(v: number | null | undefined, digits = 1, unit = true): string {
  if (!isNum(v)) return DASH;
  const x = v * 100;
  const r = Number(x.toFixed(digits));
  const sign = r > 0 ? '+' : r < 0 ? MINUS : '±';
  return `${sign}${Math.abs(r).toFixed(digits)}${unit ? `${THIN}pp` : ''}`;
}

/** Half-width of an interval in percentage points: "±1.4". */
export function fmtPM(lo: number | null | undefined, hi: number | null | undefined, digits = 1): string {
  if (!isNum(lo) || !isNum(hi)) return '';
  return `±${(((hi - lo) / 2) * 100).toFixed(digits)}`;
}

/** fmtMastery(45000) → "45k", 1_200_000 → "1.2M", 2500 → "2.5k", 0 → "0" */
export function fmtMastery(v: number | null | undefined): string {
  if (!isNum(v)) return DASH;
  const a = Math.abs(v);
  const trim = (x: number, d: number) => {
    const s = x.toFixed(d);
    return s.includes('.') ? s.replace(/\.?0+$/, '') : s;
  };
  if (a >= 1_000_000) return `${trim(v / 1_000_000, a >= 10_000_000 ? 0 : 1)}M`;
  if (a >= 1000) return `${trim(v / 1000, a >= 100_000 ? 0 : a >= 10_000 ? 0 : 1)}k`;
  return String(Math.round(v));
}

/** Big counts with narrow thin separators: 1234567 → "1 234 567". */
export function fmtInt(v: number | null | undefined): string {
  if (!isNum(v)) return DASH;
  const s = Math.round(Math.abs(v)).toString();
  const grouped = s.replace(/\B(?=(\d{3})+(?!\d))/g, THIN);
  return v < 0 ? `${MINUS}${grouped}` : grouped;
}

/** Compact count: 61234 → "61.2k", 612340 → "612k", 1.2e6 → "1.2M". */
export function fmtCompact(v: number | null | undefined): string {
  if (!isNum(v)) return DASH;
  if (Math.abs(v) < 10_000) return fmtInt(v);
  return fmtMastery(v);
}

/** Small rates like pick/ban rate: 0.0412 → "4.1%", 0.0004 → "0.04%". */
export function fmtRate(v: number | null | undefined): string {
  if (!isNum(v)) return DASH;
  const p = v * 100;
  if (p > 0 && p < 0.1) return `${p.toFixed(2)}%`;
  return `${p.toFixed(1)}%`;
}

/** "Nov 12, 2026" */
export function fmtDate(iso: string | null | undefined): string {
  if (!iso) return DASH;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return DASH;
  return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' });
}

/** "Nov 12 – Dec 1, 2026" (collapses the year when equal). */
export function fmtDateRange(a: string | null | undefined, b: string | null | undefined): string {
  if (!a || !b) return DASH;
  const da = new Date(a);
  const db = new Date(b);
  if (Number.isNaN(da.getTime()) || Number.isNaN(db.getTime())) return DASH;
  const sameYear = da.getUTCFullYear() === db.getUTCFullYear();
  const left = da.toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
    timeZone: 'UTC',
    ...(sameYear ? {} : { year: 'numeric' }),
  });
  return `${left} – ${fmtDate(b)}`;
}

/** Interval as "49.8–52.7%" */
export function fmtInterval(lo: number | null | undefined, hi: number | null | undefined, digits = 1): string {
  if (!isNum(lo) || !isNum(hi)) return '';
  return `${fmtPctNum(lo, digits)}–${fmtPctNum(hi, digits)}%`;
}

export { isNum };
