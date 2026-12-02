// Colour system for data. Values validated with the dataviz skill's validate_palette.js against the
// panel surface #151515 (dark):
//  - SERIES (lines on the champion chart): dark-mode default slots 1–4, adjacent CVD ΔE ≥ 11.1, all ≥ 3:1.
//  - Diverging text inks: cool blue (below 50%) ↔ warm lime-green (above), protan/deutan ΔE 25 between poles,
//    neutral grey midpoint so "≈ 50%" reads as "nothing to see".

export const SERIES = ['#338ced', '#e76624', '#00a888', '#d28e05'] as const;
export const ACCENT = SERIES[0];

const DIV_LOW = '#7fb0ff';
const DIV_MID = '#b4b4bc';
const DIV_HIGH = '#b5e07a';

type Lab = [number, number, number];

function hexToRgb(hex: string): [number, number, number] {
  const h = hex.replace('#', '');
  return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16) / 255) as [number, number, number];
}
const toLinear = (c: number) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
const toGamma = (c: number) => (c <= 0.0031308 ? 12.92 * c : 1.055 * c ** (1 / 2.4) - 0.055);

function hexToOklab(hex: string): Lab {
  const [r, g, b] = hexToRgb(hex).map(toLinear) as [number, number, number];
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return [
    0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s,
    1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s,
  ];
}

function oklabToHex([L, a, b]: Lab): string {
  const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3;
  const m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3;
  const s = (L - 0.0894841775 * a - 1.291485548 * b) ** 3;
  const rgb = [
    4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s,
  ];
  return (
    '#' +
    rgb
      .map((c) => Math.round(Math.min(1, Math.max(0, toGamma(c))) * 255).toString(16).padStart(2, '0'))
      .join('')
  );
}

const LOW = hexToOklab(DIV_LOW);
const MID = hexToOklab(DIV_MID);
const HIGH = hexToOklab(DIV_HIGH);

const mix = (a: Lab, b: Lab, t: number): Lab => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];

/** t in [-1, 1] → diverging colour (−1 = cool, 0 = neutral, +1 = warm). */
export function diverging(t: number): string {
  const c = Math.max(-1, Math.min(1, t));
  const e = Math.abs(c) ** 0.85;
  return oklabToHex(c < 0 ? mix(MID, LOW, e) : mix(MID, HIGH, e));
}

/** Win-rate ink: centred on 50 %, saturates at ±5 pp. */
export function wrColor(wr: number | null | undefined): string | undefined {
  if (typeof wr !== 'number' || !Number.isFinite(wr)) return undefined;
  return diverging((wr - 0.5) / 0.05);
}

/** Difference ink (payoff Δ, deviation from average): centred on 0, saturates at ±6 pp. */
export function deltaColor(d: number | null | undefined, span = 0.06): string | undefined {
  if (typeof d !== 'number' || !Number.isFinite(d)) return undefined;
  return diverging(d / span);
}
