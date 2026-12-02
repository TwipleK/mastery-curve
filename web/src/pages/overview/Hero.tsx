import { useMemo } from 'react';
import { scaleLinear, scaleLog } from 'd3-scale';
import { area, curveMonotoneX, line } from 'd3-shape';
import { useData } from '../../data/DataContext';
import { fmtCompact, fmtDateRange, fmtInt, fmtMastery, fmtPct } from '../../lib/format';
import { useWidth } from '../../lib/hooks';
import { diverging, wrColor } from '../../lib/color';

/** The pooled curve across every champion, drawn large as the hero's visual. */
function GlobalCurve() {
  const { data } = useData();
  const [ref, width] = useWidth<HTMLDivElement>(460);
  const grid = data.meta.curveGrid;
  const g = data.global;
  const h = 190;
  const geo = useMemo(() => {
    if (!g?.curve?.length || g.curve.length !== grid.length) return null;
    const padL = 64;
    const padR = 64;
    const x = scaleLog()
      .domain([grid[0] ?? 1000, grid[grid.length - 1] ?? 2e6])
      .range([padL, Math.max(padL + 50, width - padR)]);
    const vals = g.curve.flatMap((p) => [p.lo, p.hi]);
    const fg = g.firstGame?.wr;
    if (typeof fg === 'number') vals.push(fg);
    vals.push(0.5);
    const lo = Math.min(...vals);
    const hi = Math.max(...vals);
    const pad = Math.max(0.004, (hi - lo) * 0.12);
    const y = scaleLinear().domain([lo - pad, hi + pad]).range([h - 30, 44]);
    const pts = g.curve.map((p, i) => ({ m: grid[i] ?? 1000, ...p }));
    const path = line<(typeof pts)[number]>()
      .x((d) => x(d.m))
      .y((d) => y(d.wr))
      .curve(curveMonotoneX)(pts);
    const band = area<(typeof pts)[number]>()
      .x((d) => x(d.m))
      .y0((d) => y(d.lo))
      .y1((d) => y(d.hi))
      .curve(curveMonotoneX)(pts);
    const last = pts[pts.length - 1]!;
    return { x, y, path, band, last, fg: typeof fg === 'number' ? fg : null, padL };
  }, [g, grid, width]);

  return (
    <div className="hero-curve" ref={ref}>
      {geo && (
        <svg width={width} height={h} role="img" aria-label={`Pooled win rate rises from ${fmtPct(geo.fg)} in a first game to ${fmtPct(geo.last.wr)} at ${fmtMastery(geo.last.m)} mastery.`}>
          <defs>
            {/* the line colours itself by win rate: same diverging scale as every number on the site */}
            <linearGradient id="heroLine" gradientUnits="userSpaceOnUse" x1="0" x2="0" y1={geo.y(0.45)} y2={geo.y(0.55)}>
              {[0, 0.25, 0.5, 0.75, 1].map((t) => (
                <stop key={t} offset={`${t * 100}%`} stopColor={diverging(t * 2 - 1)} />
              ))}
            </linearGradient>
          </defs>
          <line x1={0} x2={width} y1={geo.y(0.5)} y2={geo.y(0.5)} className="hero-fifty" />
          <text x={width - 2} y={geo.y(0.5) - 6} textAnchor="end" className="hero-axis">
            50%
          </text>
          {geo.band && <path d={geo.band} fill="url(#heroLine)" opacity={0.1} />}
          {geo.path && <path d={geo.path} fill="none" stroke="url(#heroLine)" strokeWidth={2.5} strokeLinecap="round" />}
          {geo.fg !== null && (
            <>
              <line
                x1={18}
                x2={geo.padL - 8}
                y1={geo.y(geo.fg)}
                y2={geo.y(geo.fg)}
                stroke={wrColor(geo.fg)}
                strokeWidth={2.5}
                strokeLinecap="round"
              />
              <text x={18} y={geo.y(geo.fg) - 22} className="hero-lab">
                {fmtPct(geo.fg)}
              </text>
              <text x={18} y={geo.y(geo.fg) - 8} className="hero-axis">
                first game
              </text>
            </>
          )}
          <circle cx={geo.x(geo.last.m)} cy={geo.y(geo.last.wr)} r={4} fill={wrColor(geo.last.wr)} stroke="var(--panel)" strokeWidth={2} />
          <text x={width - 2} y={geo.y(geo.last.wr) - 26} textAnchor="end" className="hero-lab">
            {fmtPct(geo.last.wr)}
          </text>
          <text x={width - 2} y={geo.y(geo.last.wr) - 12} textAnchor="end" className="hero-axis">
            at {fmtMastery(geo.last.m)} mastery
          </text>
          {[1e3, 1e4, 1e5, 1e6].map((t) => (
            <text key={t} x={geo.x(t)} y={h - 6} textAnchor="middle" className="hero-axis">
              {fmtMastery(t)}
            </text>
          ))}
        </svg>
      )}
    </div>
  );
}

export function Hero() {
  const { data } = useData();
  const m = data.meta;
  const patches = m.patches ?? [];
  const regions = m.platforms ?? [];
  const patchText =
    patches.length === 0
      ? '—'
      : patches.length === 1
        ? patches[0]!.patch
        : `${patches[patches.length - 1]!.patch}–${patches[0]!.patch}`;
  return (
    <section className="hero container">
      <div className="hero-copy">
        <h1>Win rate by champion mastery</h1>
        <p className="hero-lede">How much does experience on a champion change your win rate?</p>
        <ul className="hero-stats" aria-label="Dataset">
          <li className="stat-pill">
            <b>{fmtInt(m.games)}</b>
            <span>games</span>
          </li>
          <li className="stat-pill">
            <b>{fmtCompact(m.samples)}</b>
            <span>player samples</span>
          </li>
          <li className="stat-pill">
            <span>{patches.length === 1 ? 'patch' : 'patches'}</span>
            <b>{patchText}</b>
          </li>
          <li className="stat-pill">
            <b>{regions.length}</b>
            <span>{regions.length === 1 ? 'region' : 'regions'}</span>
          </li>
          <li className="stat-pill">
            <span>{fmtDateRange(m.firstGameAt, m.lastGameAt)}</span>
          </li>
          <li className="stat-pill stat-pill-accent" title="Mastery is looked up while the game is live, before any points from it are added">
            <span className="dot" aria-hidden="true" />
            <span>Exact pre-game mastery</span>
          </li>
        </ul>
      </div>
      <figure className="hero-fig panel">
        <figcaption>
          <span className="label">All champions pooled</span>
          <span className="muted">{m.queue}</span>
        </figcaption>
        <GlobalCurve />
      </figure>
    </section>
  );
}
