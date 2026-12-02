import { memo, useMemo } from 'react';
import { scaleLinear } from 'd3-scale';
import { line, curveMonotoneX } from 'd3-shape';
import type { CurvePoint } from '../types';
import { ACCENT } from '../lib/color';

interface Props {
  curve: CurvePoint[];
  /** vertical span in win-rate units; every sparkline uses the same span so slopes are comparable */
  span?: number;
  width?: number;
  height?: number;
  label?: string;
}

/**
 * Tiny win-rate curve (x = curve-grid index, which is already log-spaced). Each row is centred on its own
 * curve but uses a shared vertical span, so the steepness reads the same in every row; the hairline is 50%.
 */
export const Sparkline = memo(function Sparkline({ curve, span = 0.1, width = 88, height = 26, label }: Props) {
  const d = useMemo(() => {
    if (!curve?.length) return null;
    let lo = Infinity;
    let hi = -Infinity;
    for (const p of curve) {
      lo = Math.min(lo, p.wr);
      hi = Math.max(hi, p.wr);
    }
    const mid = (lo + hi) / 2;
    const half = Math.max(span, hi - lo) / 2;
    const domain: [number, number] = [mid - half, mid + half];
    const x = scaleLinear()
      .domain([0, curve.length - 1])
      .range([1.5, width - 1.5]);
    const y = scaleLinear().domain(domain).range([height - 2, 2]).clamp(true);
    const p = line<CurvePoint>()
      .x((_, i) => x(i))
      .y((pt) => y(pt.wr))
      .curve(curveMonotoneX)(curve);
    return { p, mid: 0.5 > domain[0] && 0.5 < domain[1] ? y(0.5) : null };
  }, [curve, span, width, height]);
  if (!d) return <span className="faint">—</span>;
  return (
    <svg width={width} height={height} className="spark" role={label ? 'img' : undefined} aria-label={label} aria-hidden={label ? undefined : true}>
      {d.mid !== null && <line x1={0} x2={width} y1={d.mid} y2={d.mid} stroke="#34343a" strokeWidth={1} />}
      {d.p && <path d={d.p} fill="none" stroke={ACCENT} strokeWidth={1.6} strokeLinecap="round" strokeLinejoin="round" />}
    </svg>
  );
});
