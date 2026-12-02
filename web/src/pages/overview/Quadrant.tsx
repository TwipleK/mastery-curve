import { memo, useCallback, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { scaleLinear } from 'd3-scale';
import type { Champion, Role } from '../../types';
import { useData } from '../../data/DataContext';
import { ChampIcon } from '../../components/ChampIcon';
import { RoleFilter } from '../../components/Controls';
import { Tooltip, type TipAnchor } from '../../components/Tooltip';
import { useWidth } from '../../lib/hooks';
import { fmtInt, fmtPct, fmtPP } from '../../lib/format';
import { deltaColor, wrColor } from '../../lib/color';
import { hasData, playsRole } from '../../lib/champ';
import { highLabel, lowLabel } from '../../lib/metrics';

interface Pt {
  c: Champion;
  x0: number; // true position
  y0: number;
  x: number; // nudged position
  y: number;
}

/** Push overlapping icons apart a little while springing them back toward their true positions. */
function relax(pts: Pt[], size: number, bounds: { x0: number; x1: number; y0: number; y1: number }) {
  const minD = size * 0.86;
  const maxShift = size * 0.7;
  for (let it = 0; it < 80; it++) {
    for (let i = 0; i < pts.length; i++) {
      const a = pts[i]!;
      for (let j = i + 1; j < pts.length; j++) {
        const b = pts[j]!;
        let dx = b.x - a.x;
        let dy = b.y - a.y;
        let d = Math.hypot(dx, dy);
        if (d >= minD) continue;
        if (d < 0.01) {
          // identical points: separate along a deterministic angle
          const ang = (i * 2.399 + j) % (Math.PI * 2);
          dx = Math.cos(ang);
          dy = Math.sin(ang);
          d = 1;
        }
        const push = ((minD - d) / d) * 0.25;
        a.x -= dx * push;
        a.y -= dy * push;
        b.x += dx * push;
        b.y += dy * push;
      }
    }
    for (const p of pts) {
      p.x += (p.x0 - p.x) * 0.04;
      p.y += (p.y0 - p.y) * 0.04;
      const sx = p.x - p.x0;
      const sy = p.y - p.y0;
      const s = Math.hypot(sx, sy);
      if (s > maxShift) {
        p.x = p.x0 + (sx / s) * maxShift;
        p.y = p.y0 + (sy / s) * maxShift;
      }
      p.x = Math.max(bounds.x0, Math.min(bounds.x1, p.x));
      p.y = Math.max(bounds.y0, Math.min(bounds.y1, p.y));
    }
  }
}

const Dot = memo(function Dot({
  p,
  size,
  onHover,
}: {
  p: Pt;
  size: number;
  onHover: (p: Pt | null, el: Element | null) => void;
}) {
  const low = p.c.confidence === 'low';
  return (
    <Link
      to={`/champion/${p.c.key}`}
      className={`q-dot${low ? ' is-low' : ''}`}
      style={{ left: p.x - size / 2, top: p.y - size / 2, width: size, height: size }}
      aria-label={`${p.c.name}: ${fmtPct(p.c.low.wr)} when new, ${fmtPct(p.c.high.wr)} when mastered`}
      onMouseEnter={(e) => onHover(p, e.currentTarget)}
      onMouseLeave={() => onHover(null, null)}
      onFocus={(e) => onHover(p, e.currentTarget)}
      onBlur={() => onHover(null, null)}
    >
      <ChampIcon champKey={p.c.key} name={p.c.name} size={size} round />
    </Link>
  );
});

export function Quadrant({ champs, role, setRole }: { champs: Champion[]; role: Role | null; setRole: (r: Role | null) => void }) {
  const { data, champions: all } = useData();
  const [ref, width] = useWidth<HTMLDivElement>(900);
  const narrow = width < 600;
  const size = narrow ? 20 : 26;
  const height = Math.round(Math.max(360, Math.min(620, narrow ? width * 1.05 : width * 0.58)));
  const m = { l: narrow ? 50 : 56, r: 14, t: 14, b: 44 };

  const gLow = data.global.low?.wr ?? null;
  const gHigh = data.global.high?.wr ?? null;

  // Axes are fixed to the full champion set so the frame doesn't jump when a role filter is applied.
  const scales = useMemo(() => {
    const usable = all.filter((c) => hasData(c) && c.low?.wr != null && c.high?.wr != null);
    const xs = usable.map((c) => c.low.wr as number);
    const ys = usable.map((c) => c.high.wr as number);
    if (gLow !== null) xs.push(gLow);
    if (gHigh !== null) ys.push(gHigh);
    const pad = (v: number[]) => {
      const lo = Math.min(...v, 0.49);
      const hi = Math.max(...v, 0.51);
      const p = (hi - lo) * 0.06;
      return [lo - p, hi + p] as [number, number];
    };
    const x = scaleLinear().domain(pad(xs)).range([m.l, width - m.r]);
    const y = scaleLinear().domain(pad(ys)).range([height - m.b, m.t]);
    return { x, y };
  }, [all, gLow, gHigh, width, height, m.l, m.r, m.b, m.t]);

  const pts = useMemo(() => {
    const list: Pt[] = champs
      .filter((c) => hasData(c) && c.low?.wr != null && c.high?.wr != null && playsRole(c, role))
      .map((c) => {
        const x0 = scales.x(c.low.wr as number);
        const y0 = scales.y(c.high.wr as number);
        return { c, x0, y0, x: x0, y: y0 };
      });
    relax(list, size, { x0: m.l + size / 2, x1: width - m.r - size / 2, y0: m.t + size / 2, y1: height - m.b - size / 2 });
    // low-confidence first so confident champions paint on top
    list.sort((a, b) => (a.c.confidence === 'low' ? 0 : 1) - (b.c.confidence === 'low' ? 0 : 1));
    return list;
  }, [champs, role, scales, size, width, height, m.l, m.r, m.t, m.b]);

  const [tip, setTip] = useState<{ p: Pt; anchor: TipAnchor } | null>(null);
  const onHover = useCallback((p: Pt | null, el: Element | null) => {
    if (!p || !el) return setTip(null);
    const r = el.getBoundingClientRect();
    setTip({ p, anchor: { x: r.left + r.width / 2, y: r.top, h: r.height } });
  }, []);

  const { x, y } = scales;
  const xTicks = x.ticks(narrow ? 4 : 7);
  const yTicks = y.ticks(narrow ? 5 : 7);
  const rx = gLow !== null ? x(gLow) : (m.l + width - m.r) / 2;
  const ry = gHigh !== null ? y(gHigh) : (m.t + height - m.b) / 2;

  return (
    <section className="section container" aria-labelledby="quad-h">
      <div className="section-head">
        <div>
          <h2 id="quad-h">New hands vs. mastered hands</h2>
          <p>
            Each champion's win rate with {lowLabel(data.meta)} mastery (left to right) against {highLabel(data.meta)}{' '}
            mastery (bottom to top). Dashed lines mark the all-champion averages.
          </p>
        </div>
        <RoleFilter value={role} onChange={setRole} />
      </div>
      <div className="panel quad-panel">
        <div className="quad" ref={ref} style={{ height }}>
          <svg width={width} height={height} className="quad-svg" aria-hidden="true">
            {xTicks.map((t) => (
              <g key={`x${t}`}>
                <line x1={x(t)} x2={x(t)} y1={m.t} y2={height - m.b} className="grid" />
                <text x={x(t)} y={height - m.b + 16} textAnchor="middle" className="tick">
                  {fmtPct(t, 0)}
                </text>
              </g>
            ))}
            {yTicks.map((t) => (
              <g key={`y${t}`}>
                <line x1={m.l} x2={width - m.r} y1={y(t)} y2={y(t)} className="grid" />
                <text x={m.l - 8} y={y(t) + 4} textAnchor="end" className="tick">
                  {fmtPct(t, 0)}
                </text>
              </g>
            ))}
            <line x1={rx} x2={rx} y1={m.t} y2={height - m.b} className="ref" />
            <line x1={m.l} x2={width - m.r} y1={ry} y2={ry} className="ref" />
            <g className={narrow ? 'q-caps is-narrow' : 'q-caps'}>
              <text x={m.l + 8} y={m.t + 16} className="q-cap">
                Mastery monsters
              </text>
              {!narrow && (
                <text x={m.l + 8} y={m.t + 31} className="q-sub">
                  hard start, high ceiling
                </text>
              )}
              <text x={width - m.r - 8} y={narrow ? m.t + 30 : m.t + 16} textAnchor="end" className="q-cap">
                {narrow ? 'Strong everywhere' : 'Strong at every level'}
              </text>
              <text x={width - m.r - 8} y={height - m.b - (narrow ? 22 : 25)} textAnchor="end" className="q-cap">
                Easy pick-ups
              </text>
              {!narrow && (
                <text x={width - m.r - 8} y={height - m.b - 10} textAnchor="end" className="q-sub">
                  good early, low ceiling
                </text>
              )}
              <text x={m.l + 8} y={height - m.b - 8} className="q-cap">
                Struggling
              </text>
            </g>
            <text x={(m.l + width - m.r) / 2} y={height - 6} textAnchor="middle" className="axis-title">
              Win rate when new ({lowLabel(data.meta)}) →
            </text>
            <text
              transform={`translate(${14},${(m.t + height - m.b) / 2}) rotate(-90)`}
              textAnchor="middle"
              className="axis-title"
            >
              Win rate when mastered ({highLabel(data.meta)}) →
            </text>
            {pts.map((p) =>
              Math.hypot(p.x - p.x0, p.y - p.y0) > 4 ? (
                <g key={`l${p.c.key}`} className="q-leader">
                  <line x1={p.x0} y1={p.y0} x2={p.x} y2={p.y} />
                  <circle cx={p.x0} cy={p.y0} r={1.6} />
                </g>
              ) : null,
            )}
          </svg>
          <div className="quad-layer">
            {pts.map((p) => (
              <Dot key={p.c.key} p={p} size={size} onHover={onHover} />
            ))}
          </div>
        </div>
      </div>
      <Tooltip anchor={tip?.anchor ?? null}>
        {tip && (
          <>
            <div className="tt-head">
              <ChampIcon champKey={tip.p.c.key} name={tip.p.c.name} size={24} />
              <strong>{tip.p.c.name}</strong>
            </div>
            <div className="tt-row">
              <span>When new</span>
              <span style={{ color: wrColor(tip.p.c.low.wr) }}>{fmtPct(tip.p.c.low.wr)}</span>
            </div>
            <div className="tt-row">
              <span>When mastered</span>
              <span style={{ color: wrColor(tip.p.c.high.wr) }}>{fmtPct(tip.p.c.high.wr)}</span>
            </div>
            <div className="tt-row">
              <span>Payoff</span>
              <span style={{ color: deltaColor(tip.p.c.delta) }}>{fmtPP(tip.p.c.delta)}</span>
            </div>
            <div className="tt-row">
              <span>Games</span>
              <span>{fmtInt(tip.p.c.n)}</span>
            </div>
            {tip.p.c.confidence === 'low' && <div className="tt-note">Few games — treat as a rough estimate.</div>}
          </>
        )}
      </Tooltip>
    </section>
  );
}
