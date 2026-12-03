import { useCallback, useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react';
import { scaleLinear, scaleLog } from 'd3-scale';
import { area, curveMonotoneX, line } from 'd3-shape';
import { bisectCenter } from 'd3-array';
import type { Champion, CurveBlock, CurvePoint, RangeStat } from '../../types';
import { useData } from '../../data/DataContext';
import { Tooltip, type TipAnchor } from '../../components/Tooltip';
import { useWidth } from '../../lib/hooks';
import { ACCENT, SERIES } from '../../lib/color';
import { fmtInt, fmtInterval, fmtMastery, fmtPct, fmtPM } from '../../lib/format';
import { binCentre, binIndexFor, hasData } from '../../lib/champ';

const X_TICKS = [1e3, 3e3, 1e4, 3e4, 1e5, 3e5, 1e6];
const X_TICKS_NARROW = [1e3, 1e4, 1e5, 1e6];
const GLOBAL_INK = '#7c7c86';
const RAW_INK = '#9cc6f7';

export interface ChartSeries {
  id: string;
  name: string;
  color: string;
  kind: 'main' | 'compare' | 'global';
  curve: CurvePoint[];
  firstGame: RangeStat | null;
}

type Hover = { kind: 'slot' } | { kind: 'grid'; i: number } | null;
type Details = { avg: boolean; raw: boolean; dist: boolean };
const DETAILS_KEY = 'mc.chart.details';
const DETAIL_LABELS: { k: keyof Details; label: string; hint: string }[] = [
  { k: 'avg', label: 'Average', hint: 'All-champion curve for comparison' },
  { k: 'raw', label: 'Raw bins', hint: 'Raw win rate per mastery bin (dot size = games)' },
  { k: 'dist', label: 'Distribution', hint: 'Share of games by mastery' },
];
function loadDetails(): Details {
  try {
    const v = JSON.parse(localStorage.getItem(DETAILS_KEY) ?? '{}') as Partial<Details>;
    return { avg: !!v.avg, raw: !!v.raw, dist: !!v.dist };
  } catch {
    return { avg: false, raw: false, dist: false };
  }
}

function seriesOf(block: CurveBlock, id: string, name: string, color: string, kind: ChartSeries['kind'], gridLen: number): ChartSeries | null {
  if (!block || !Array.isArray(block.curve) || block.curve.length !== gridLen) return null;
  if (kind !== 'global' && !hasData(block)) return null;
  return { id, name, color, kind, curve: block.curve, firstGame: block.firstGame ?? null };
}

const isNum = (v: number | null | undefined): v is number => typeof v === 'number' && Number.isFinite(v);

export function MasteryChart({ champ, compares }: { champ: Champion; compares: Champion[] }) {
  const { data } = useData();
  const meta = data.meta;
  const grid = meta.curveGrid;
  const bins = meta.bins;
  const [wrapRef, width] = useWidth<HTMLDivElement>(900);
  const svgRef = useRef<SVGSVGElement>(null);
  const clipId = useId().replace(/:/g, '');
  const [hover, setHover] = useState<Hover>(null);
  const [histHover, setHistHover] = useState<number | null>(null);
  const [anchor, setAnchor] = useState<TipAnchor | null>(null);
  const [histAnchor, setHistAnchor] = useState<TipAnchor | null>(null);
  const [show, setShow] = useState<Details>(loadDetails);
  const toggle = (k: keyof Details) =>
    setShow((d) => {
      const n = { ...d, [k]: !d[k] };
      try {
        localStorage.setItem(DETAILS_KEY, JSON.stringify(n));
      } catch {
        /* private mode */
      }
      return n;
    });

  const series = useMemo(() => {
    const out: ChartSeries[] = [];
    const g = seriesOf(data.global, 'global', 'All champions', GLOBAL_INK, 'global', grid.length);
    if (g && show.avg) out.push(g);
    compares.forEach((c, i) => {
      const s = seriesOf(c, c.key, c.name, SERIES[(i + 1) % SERIES.length]!, 'compare', grid.length);
      if (s) out.push(s);
    });
    const main = seriesOf(champ, champ.key, champ.name, ACCENT, 'main', grid.length);
    if (main) out.push(main);
    return out;
  }, [data.global, compares, champ, grid.length, show.avg]);

  const main = series.find((s) => s.kind === 'main') ?? null;
  const globalS = useMemo(() => seriesOf(data.global, 'global', 'All champions', GLOBAL_INK, 'global', grid.length), [data.global, grid.length]);
  // reading order for legend and tooltip: champion, compared champions (in chip order), all champions
  const ordered = useMemo(() => {
    const rank = (s: ChartSeries) => (s.kind === 'main' ? 0 : s.kind === 'compare' ? 1 : 2);
    return series.map((s, i) => ({ s, i })).sort((a, b) => rank(a.s) - rank(b.s) || a.i - b.i).map((x) => x.s);
  }, [series]);
  const narrow = width < 560;
  const showEndLabels = !narrow;

  const geo = useMemo(() => {
    const mL = narrow ? 34 : 44;
    const mR = showEndLabels ? 62 : 10;
    const slotW = narrow ? 32 : 44;
    const gap = narrow ? 14 : 22;
    const top = 14;
    const H = narrow ? 250 : 340;
    const axisBand = 26;
    const histTop = top + H + axisBand + 22;
    const histH = narrow ? 48 : 60;
    const height = show.dist ? histTop + histH + 4 : top + H + axisBand + 2;
    const g0 = grid[0] ?? 1000;
    const gN = grid[grid.length - 1] ?? 2_000_000;
    const x = scaleLog().domain([g0, gN]).range([mL + slotW + gap, Math.max(mL + slotW + gap + 60, width - mR)]);
    const slot = { x0: mL, x1: mL + slotW, c: mL + slotW / 2 };

    // y-domain: everything we draw as a model value + raw bins with a decent sample; always ≥ 44–56%
    const vals: number[] = [0.44, 0.56];
    for (const s of series) {
      for (const p of s.curve) {
        if (s.kind === 'main') vals.push(p.lo, p.hi);
        else vals.push(p.wr);
      }
      const fg = s.firstGame;
      if (fg && isNum(fg.wr)) vals.push(fg.wr);
      if (s.kind === 'main' && fg && isNum(fg.lo95) && isNum(fg.hi95)) vals.push(fg.lo95, fg.hi95);
    }
    if (show.raw)
      champ.bins?.forEach((b) => {
        if (b && b.n >= 100 && isNum(b.wr)) vals.push(b.wr);
      });
    const lo = Math.min(...vals.filter(isNum));
    const hi = Math.max(...vals.filter(isNum));
    const pad = (hi - lo) * 0.05;
    const y = scaleLinear()
      .domain([Math.max(0.2, lo - pad), Math.min(0.8, hi + pad)])
      .range([top + H, top])
      .nice();
    return { mL, mR, slotW, gap, top, H, axisBand, histTop, histH, height, x, y, slot, g0, gN };
  }, [width, narrow, showEndLabels, grid, series, champ.bins, show.raw, show.dist]);

  const { x, y, slot, top, H, mL, histTop, histH, height, g0, gN } = geo;
  const plotX1 = width - geo.mR;

  const paths = useMemo(() => {
    const ln = line<CurvePoint>()
      .x((_, i) => x(grid[i] ?? g0))
      .y((p) => y(p.wr))
      .curve(curveMonotoneX);
    const band = area<CurvePoint>()
      .x((_, i) => x(grid[i] ?? g0))
      .y0((p) => y(p.lo))
      .y1((p) => y(p.hi))
      .curve(curveMonotoneX);
    return series.map((s) => ({ s, d: ln(s.curve) ?? '', band: s.kind === 'main' ? (band(s.curve) ?? '') : '' }));
  }, [series, x, y, grid, g0]);

  // raw bin estimates
  const raw = useMemo(() => {
    const bs = champ.bins ?? [];
    const maxN = Math.max(1, ...bs.map((b) => b?.n ?? 0));
    return bins
      .map((bin, i) => {
        const b = bs[i];
        if (!b || !(b.n > 0) || !isNum(b.wr)) return null;
        const cx = i === 0 || (bin.lo === 0 && bin.hi === 0) ? slot.c : x(binCentre(bin, gN));
        const r = 2.5 + 4 * Math.sqrt(b.n / maxN);
        return { i, b, bin, cx, cy: y(b.wr), r };
      })
      .filter((v): v is NonNullable<typeof v> => v !== null);
  }, [champ.bins, bins, slot.c, x, y, gN]);

  // histogram: share of the champion's games by bin
  const hist = useMemo(() => {
    const bs = champ.bins ?? [];
    const total = bs.reduce((a, b) => a + (b?.n ?? 0), 0);
    if (!total) return [];
    const shares = bins.map((_, i) => (bs[i]?.n ?? 0) / total);
    const maxS = Math.max(...shares, 0.0001);
    const h = scaleLinear().domain([0, maxS]).range([0, histH - 14]);
    return bins.map((bin, i) => {
      const isFirst = bin.lo === 0 && bin.hi === 0;
      const x0 = isFirst ? slot.x0 + 8 : x(Math.max(bin.lo, g0)) + 1;
      const x1 = isFirst ? slot.x1 - 8 : x(Math.min(bin.hi ?? gN, gN)) - 1;
      const bh = shares[i]! > 0 ? Math.max(1.5, h(shares[i]!)) : 0;
      return { i, bin, share: shares[i]!, n: bs[i]?.n ?? 0, x0, x1, h: bh, isMax: shares[i] === maxS };
    });
  }, [champ.bins, bins, histH, slot.x0, slot.x1, x, g0, gN]);

  // ---- interaction ------------------------------------------------------------------------------

  const anchorFor = useCallback(
    (h: Hover): TipAnchor | null => {
      const svg = svgRef.current;
      if (!svg || !h) return null;
      const r = svg.getBoundingClientRect();
      if (h.kind === 'slot') {
        const v = main?.firstGame?.wr;
        return { x: r.left + slot.c, y: r.top + (isNum(v) ? y(v) : top + H / 2) };
      }
      const m = grid[h.i] ?? g0;
      const v = main?.curve[h.i]?.wr;
      return { x: r.left + x(m), y: r.top + (isNum(v) ? y(v) : top + H / 2) };
    },
    [main, slot.c, y, x, grid, g0, top, H],
  );

  const logGrid = useMemo(() => grid.map((m) => Math.log(m)), [grid]);

  const onMove = (e: PointerEvent<SVGRectElement>) => {
    const svg = svgRef.current;
    if (!svg) return;
    const lx = e.clientX - svg.getBoundingClientRect().left;
    let h: Hover;
    if (lx < slot.x1 + geo.gap / 2) h = { kind: 'slot' };
    else {
      const m = x.invert(Math.max(x.range()[0]!, Math.min(x.range()[1]!, lx)));
      h = { kind: 'grid', i: Math.max(0, Math.min(grid.length - 1, bisectCenter(logGrid, Math.log(m)))) };
    }
    setHover(h);
    setAnchor(anchorFor(h));
  };
  const onLeave = () => {
    setHover(null);
    setAnchor(null);
  };
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const last = grid.length - 1;
    let h: Hover = hover;
    const step = e.shiftKey ? 5 : 1;
    if (e.key === 'ArrowRight') h = !hover ? { kind: 'slot' } : hover.kind === 'slot' ? { kind: 'grid', i: 0 } : { kind: 'grid', i: Math.min(last, hover.i + step) };
    else if (e.key === 'ArrowLeft') h = !hover || hover.kind === 'slot' ? { kind: 'slot' } : hover.i - step < 0 ? { kind: 'slot' } : { kind: 'grid', i: hover.i - step };
    else if (e.key === 'Home') h = { kind: 'slot' };
    else if (e.key === 'End') h = { kind: 'grid', i: last };
    else if (e.key === 'Escape') h = null;
    else return;
    e.preventDefault();
    setHover(h);
    setAnchor(anchorFor(h));
  };

  useEffect(() => {
    if (!hover && histHover === null) return;
    const clear = () => {
      setHover(null);
      setAnchor(null);
      setHistHover(null);
      setHistAnchor(null);
    };
    window.addEventListener('scroll', clear, { passive: true });
    return () => window.removeEventListener('scroll', clear);
  }, [hover, histHover]);

  const activeBin =
    hover?.kind === 'slot' ? 0 : hover?.kind === 'grid' ? binIndexFor(bins, Math.max(1, grid[hover.i] ?? 1000)) : histHover;
  const crossX = hover?.kind === 'slot' ? slot.c : hover?.kind === 'grid' ? x(grid[hover.i] ?? g0) : null;

  // ---- static decorations -----------------------------------------------------------------------

  const yTicks = y.ticks(narrow ? 4 : 5);
  const xTicks = narrow ? X_TICKS_NARROW : X_TICKS;
  const fiftyY = y(0.5);

  // breakeven annotation on the main curve
  const be = champ.breakeven;
  const beX = isNum(be) && be > 0 && main ? x(Math.max(g0, Math.min(gN, be))) : null;

  // end-of-line labels (value at the end); dropped when they would collide
  const endLabels = useMemo(() => {
    if (!showEndLabels) return [];
    const items = series
      .map((s) => {
        const p = s.curve[s.curve.length - 1];
        return p ? { s, v: p.wr, ly: y(p.wr) } : null;
      })
      .filter((v): v is NonNullable<typeof v> => v !== null)
      .sort((a, b) => (a.s.kind === 'main' ? -1 : b.s.kind === 'main' ? 1 : a.s.kind === 'compare' ? -1 : 1));
    const kept: typeof items = [];
    for (const it of items) if (kept.every((k) => Math.abs(k.ly - it.ly) >= 13)) kept.push(it);
    return kept;
  }, [series, y, showEndLabels]);

  const summary = main
    ? `Win rate versus mastery for ${champ.name}: ${fmtPct(main.firstGame?.wr)} in a first game, ${fmtPct(main.curve[0]?.wr)} at ${fmtMastery(g0)} mastery, ${fmtPct(main.curve[main.curve.length - 1]?.wr)} at ${fmtMastery(gN)}.`
    : `Not enough games for ${champ.name} yet.`;

  const tipSeries = show.avg || !globalS ? ordered : [...ordered, globalS];
  const hoveredGridM = hover?.kind === 'grid' ? (grid[hover.i] ?? g0) : null;
  const tipBin = activeBin !== null && activeBin !== undefined ? champ.bins?.[activeBin] : undefined;
  const tipBinMeta = activeBin !== null && activeBin !== undefined ? bins[activeBin] : undefined;

  return (
    <div className="mchart">
      <div className="mchart-top">
        <ul className="legend" aria-label="Legend">
          {ordered.map((s) => (
            <li key={s.id}>
              <svg width="18" height="10" aria-hidden="true">
                <line x1="1" x2="17" y1="5" y2="5" stroke={s.color} strokeWidth={s.kind === 'main' ? 2.5 : 2}
                  strokeDasharray={s.kind === 'global' ? '4 3' : undefined} strokeLinecap="round" />
              </svg>
              <span>{s.kind === 'global' ? 'All champions' : s.name}</span>
            </li>
          ))}
          {show.raw && raw.length > 0 && (
            <li>
              <svg width="10" height="10" aria-hidden="true">
                <circle cx="5" cy="5" r="3.5" fill={RAW_INK} />
              </svg>
              <span>Raw bins</span>
            </li>
          )}
        </ul>
        <div className="mchart-toggles" role="group" aria-label="Show details">
          {DETAIL_LABELS.map(({ k, label, hint }) => (
            <button key={k} type="button" className="chip chip-sm" aria-pressed={show[k]} title={hint} onClick={() => toggle(k)}>
              {label}
            </button>
          ))}
        </div>
      </div>
      <div
        className="mchart-plot"
        ref={wrapRef}
        tabIndex={0}
        role="group"
        aria-label={`${summary} Use the arrow keys to read values along the curve.`}
        onKeyDown={onKey}
        onBlur={onLeave}
      >
        <svg ref={svgRef} width={width} height={height} role="img" aria-label={summary}>
          <defs>
            <clipPath id={`clip-${clipId}`}>
              <rect x={slot.x0 - 6} y={top} width={plotX1 - slot.x0 + 12} height={H} />
            </clipPath>
          </defs>

          {/* first-game slot */}
          
          <text x={slot.c} y={top + H + 17} textAnchor="middle" className="tick">
            {narrow ? '1st' : '1st game'}
          </text>

          {/* grid */}
          {yTicks.map((t) => (
            <g key={`y${t}`}>
              <line x1={slot.x0} x2={plotX1} y1={y(t)} y2={y(t)} className="grid" />
              <text x={mL - 8} y={y(t) + 4} textAnchor="end" className="tick">
                {fmtPct(t, 0)}
              </text>
            </g>
          ))}
          {xTicks.map((t) => (
            <g key={`x${t}`}>
              <text x={x(t)} y={top + H + 17} textAnchor="middle" className="tick">
                {fmtMastery(t)}
              </text>
            </g>
          ))}
          <line x1={slot.x0} x2={slot.x1} y1={top + H} y2={top + H} className="axis" />
          <line x1={x.range()[0]} x2={plotX1} y1={top + H} y2={top + H} className="axis" />
          {/* axis break */}
          <g className="axis-break">
            <line x1={slot.x1 + geo.gap / 2 - 5} y1={top + H + 5} x2={slot.x1 + geo.gap / 2 - 1} y2={top + H - 5} />
            <line x1={slot.x1 + geo.gap / 2 + 1} y1={top + H + 5} x2={slot.x1 + geo.gap / 2 + 5} y2={top + H - 5} />
          </g>
          <text x={plotX1} y={top + H + 17} textAnchor="end" className="tick tick-unit" dx={narrow ? 0 : 0}>
            {narrow ? '' : 'mastery'}
          </text>

          {/* 50% reference */}
          <line x1={slot.x0} x2={plotX1} y1={fiftyY} y2={fiftyY} className="fifty" />

          <g clipPath={`url(#clip-${clipId})`}>
            {/* bands, then lines (global under compares under main) */}
            {paths.map(({ s, band }) => (s.kind === 'main' && band ? <path key={`b${s.id}`} d={band} fill={s.color} opacity={0.1} /> : null))}

            {/* first game (mastery 0): a point joined to the 1k start of the curve by a dashed bridge.
                The dash marks the axis break - the segment connects two estimates, it is not modelled in between. */}
            {series.map((s) => {
              const fg = s.firstGame;
              const p0 = s.curve[0];
              if (!fg || !isNum(fg.wr)) return null;
              const isMain = s.kind === 'main';
              const bw = 10;
              return (
                <g key={`fg${s.id}`}>
                  {isMain && isNum(fg.lo95) && isNum(fg.hi95) && (
                    <rect x={slot.c - bw / 2} y={y(fg.hi95)} width={bw} height={Math.max(1, y(fg.lo95) - y(fg.hi95))} rx={bw / 2} fill={s.color} opacity={0.14} />
                  )}
                  {p0 && isNum(p0.wr) && (
                    <line
                      x1={slot.c}
                      y1={y(fg.wr)}
                      x2={x(grid[0] ?? g0)}
                      y2={y(p0.wr)}
                      stroke={s.color}
                      strokeWidth={isMain ? 2 : 1.5}
                      strokeDasharray="2 4"
                      strokeLinecap="round"
                      opacity={isMain ? 0.9 : 0.7}
                    />
                  )}
                  <circle cx={slot.c} cy={y(fg.wr)} r={isMain ? 4 : 3} fill={s.kind === 'global' ? 'var(--panel)' : s.color} stroke={s.color} strokeWidth={s.kind === 'global' ? 1.5 : 0} />
                </g>
              );
            })}

            {paths.map(({ s, d }) => (
              <path
                key={`l${s.id}`}
                d={d}
                fill="none"
                stroke={s.color}
                strokeWidth={s.kind === 'main' ? 2.5 : 2}
                strokeDasharray={s.kind === 'global' ? '5 4' : undefined}
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            ))}

            {/* raw bins: whiskers + dots */}
            {show.raw && raw.map((p) => (
              <g key={`r${p.i}`} className={`raw${activeBin === p.i ? ' is-active' : ''}`} opacity={p.b.n < 30 ? 0.45 : 1}>
                {activeBin === p.i && isNum(p.b.lo95) && isNum(p.b.hi95) && (
                  <>
                    <line x1={p.cx} x2={p.cx} y1={y(p.b.lo95)} y2={y(p.b.hi95)} stroke={RAW_INK} strokeWidth={1.25} opacity={0.7} />
                    <line x1={p.cx - 3} x2={p.cx + 3} y1={y(p.b.lo95)} y2={y(p.b.lo95)} stroke={RAW_INK} strokeWidth={1.25} opacity={0.7} />
                    <line x1={p.cx - 3} x2={p.cx + 3} y1={y(p.b.hi95)} y2={y(p.b.hi95)} stroke={RAW_INK} strokeWidth={1.25} opacity={0.7} />
                  </>
                )}
                <circle cx={p.cx} cy={p.cy} r={p.r} fill={RAW_INK} fillOpacity={0.7} stroke="var(--panel)" strokeWidth={1.5} />
              </g>
            ))}
          </g>

          {/* breakeven annotation */}
          {beX !== null && hover === null && (
            <g className="breakeven">
              <circle cx={beX} cy={fiftyY} r={4} fill={ACCENT} stroke="var(--panel)" strokeWidth={2} />
              <text x={beX + 8} y={Math.min(top + H - 8, fiftyY + 18)} className="annot">
                50% at ~{fmtMastery(be)}
              </text>
            </g>
          )}

          {/* end labels */}
          {endLabels.map(({ s, v, ly }) => (
            <text key={`e${s.id}`} x={plotX1 + 8} y={ly + 4} className={`end-label${s.kind === 'main' ? ' is-main' : ''}`}>
              {fmtPct(v)}
            </text>
          ))}

          {/* crosshair */}
          {crossX !== null && (
            <g className="cross" pointerEvents="none">
              <line x1={crossX} x2={crossX} y1={top} y2={top + H} />
              {series.map((s) => {
                const v = hover?.kind === 'slot' ? s.firstGame?.wr : hover?.kind === 'grid' ? s.curve[hover.i]?.wr : null;
                if (!isNum(v)) return null;
                return <circle key={`c${s.id}`} cx={crossX} cy={y(v)} r={4} fill={s.color} stroke="var(--panel)" strokeWidth={2} />;
              })}
            </g>
          )}

          {/* hit area for the main plot */}
          <rect
            x={slot.x0}
            y={top}
            width={plotX1 - slot.x0}
            height={H + geo.axisBand}
            fill="transparent"
            onPointerMove={onMove}
            onPointerDown={onMove}
            onPointerLeave={onLeave}
          />

          {show.dist && (
            <>
          {/* histogram */}
          <text x={slot.x0} y={histTop - 8} className="hist-title">
            Share of games by mastery
          </text>
          <line x1={slot.x0} x2={plotX1} y1={histTop + histH - 14} y2={histTop + histH - 14} className="axis" />
          {hist.map((b) => {
            if (b.h <= 0 || b.x1 - b.x0 < 1) return null;
            const yb = histTop + histH - 14;
            const r = Math.min(3, b.h, (b.x1 - b.x0) / 2);
            const d = `M${b.x0},${yb} V${yb - b.h + r} Q${b.x0},${yb - b.h} ${b.x0 + r},${yb - b.h} H${b.x1 - r} Q${b.x1},${yb - b.h} ${b.x1},${yb - b.h + r} V${yb} Z`;
            const active = activeBin === b.i;
            return (
              <g key={`h${b.i}`}>
                <path d={d} className={`hist-bar${active ? ' is-active' : ''}`} />
                {(b.isMax || active) && (
                  <text x={(b.x0 + b.x1) / 2} y={yb - b.h - 4} textAnchor="middle" className="hist-lab">
                    {fmtPct(b.share, 0)}
                  </text>
                )}
                <rect
                  x={b.x0 - 1}
                  y={histTop - 4}
                  width={b.x1 - b.x0 + 2}
                  height={histH - 10}
                  fill="transparent"
                  onPointerEnter={(e) => {
                    setHistHover(b.i);
                    const r2 = (e.currentTarget as SVGRectElement).getBoundingClientRect();
                    setHistAnchor({ x: r2.left + r2.width / 2, y: r2.top, h: r2.height });
                  }}
                  onPointerLeave={() => {
                    setHistHover(null);
                    setHistAnchor(null);
                  }}
                />
              </g>
            );
          })}
            </>
          )}
        </svg>
      </div>

      <Tooltip anchor={anchor} placement="side">
        {hover && (
          <div className="ctip">
            <div className="ctip-head">
              {hover.kind === 'slot' ? 'First game' : <>≈ {fmtMastery(hoveredGridM)} mastery</>}
            </div>
            {tipSeries.map((s) => {
              const isSlot = hover.kind === 'slot';
              const v = isSlot ? s.firstGame?.wr : s.curve[hover.i]?.wr;
              const lo = isSlot ? s.firstGame?.lo95 : s.curve[hover.i]?.lo;
              const hi = isSlot ? s.firstGame?.hi95 : s.curve[hover.i]?.hi;
              return (
                <div className="ctip-row" key={s.id}>
                  <span className="ctip-name">
                    <span className="tt-key" style={{ background: s.kind === 'global' ? 'transparent' : s.color, borderTop: s.kind === 'global' ? `2px dashed ${s.color}` : undefined, height: s.kind === 'global' ? 0 : 2 }} />
                    {s.kind === 'global' ? 'All champions' : s.name}
                  </span>
                  <span className="ctip-val num">
                    {fmtPct(v)}
                    {s.kind === 'main' && isNum(lo) && isNum(hi) && <span className="faint"> {fmtInterval(lo, hi)}</span>}
                  </span>
                </div>
              );
            })}
            {tipBin && tipBinMeta && (
              <div className="ctip-bin">
                <span>
                  Raw, {tipBinMeta.label}
                </span>
                <span className="num">
                  {tipBin.n > 0 ? (
                    <>
                      {fmtPct(tipBin.wr)} <span className="faint">{fmtPM(tipBin.lo95, tipBin.hi95)}</span>
                    </>
                  ) : (
                    '—'
                  )}
                </span>
                <span className="faint num">{fmtInt(tipBin.n)} games</span>
              </div>
            )}
          </div>
        )}
      </Tooltip>
      <Tooltip anchor={hover ? null : histAnchor}>
        {histHover !== null && hist[histHover] && (
          <>
            <div className="tt-row">
              <span>{hist[histHover]!.bin.label}</span>
              <span className="num">{fmtPct(hist[histHover]!.share)}</span>
            </div>
            <div className="tt-row">
              <span>Games</span>
              <span className="num">{fmtInt(hist[histHover]!.n)}</span>
            </div>
          </>
        )}
      </Tooltip>
    </div>
  );
}
