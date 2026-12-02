import { memo, useCallback, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import type { Champion, Role } from '../../types';
import { useData } from '../../data/DataContext';
import { ChampIcon } from '../../components/ChampIcon';
import { RoleFilter, Segmented } from '../../components/Controls';
import { Tooltip, anchorOf, type TipAnchor } from '../../components/Tooltip';
import { METRICS, buildTiers, type MetricDef, type MetricId, type Ranked } from '../../lib/metrics';
import { fmtInt, fmtInterval, fmtPct, fmtPP } from '../../lib/format';
import { deltaColor, wrColor } from '../../lib/color';
import { useMediaQuery } from '../../lib/hooks';
import { ROLE_LABEL } from '../../lib/champ';

export function MetricValueText({ metric, value }: { metric: MetricDef; value: number | null }) {
  const color = metric.isDelta ? deltaColor(value) : wrColor(value);
  return (
    <span className="num" style={{ color }}>
      {metric.isDelta ? fmtPP(value) : fmtPct(value)}
    </span>
  );
}

export function ChampTipBody({ r, metric, total }: { r: Ranked; metric: MetricDef; total: number }) {
  const c = r.champ;
  return (
    <>
      <div className="tt-head">
        <ChampIcon champKey={c.key} name={c.name} size={24} />
        <strong>{c.name}</strong>
        <span className="faint num" style={{ marginLeft: 'auto' }}>
          #{r.rank}/{total}
        </span>
      </div>
      <div className="tt-value">
        <MetricValueText metric={metric} value={r.v.value} />
        {r.v.lo !== null && r.v.hi !== null && (
          <span className="faint num" style={{ fontSize: 12, fontWeight: 400, marginLeft: 8 }}>
            {fmtInterval(r.v.lo, r.v.hi)}
          </span>
        )}
      </div>
      <div className="tt-row">
        <span>{metric.label}</span>
        <span>{fmtInt(r.v.n)} games in range</span>
      </div>
      <div className="tt-row">
        <span>All games</span>
        <span>{fmtInt(c.n)}</span>
      </div>
      {c.confidence === 'low' && <div className="tt-note">Few games — treat as a rough estimate.</div>}
    </>
  );
}

const TierIcon = memo(function TierIcon({
  r,
  size,
  onHover,
}: {
  r: Ranked;
  size: number;
  onHover: (r: Ranked | null, el: Element | null) => void;
}) {
  const c = r.champ;
  const low = c.confidence === 'low';
  return (
    <li>
      <Link
        to={`/champion/${c.key}`}
        className={`tier-icon${low ? ' is-low' : ''}`}
        aria-label={`${c.name}${low ? ' (few games)' : ''}`}
        onMouseEnter={(e) => onHover(r, e.currentTarget)}
        onMouseLeave={() => onHover(null, null)}
        onFocus={(e) => onHover(r, e.currentTarget)}
        onBlur={() => onHover(null, null)}
      >
        <ChampIcon champKey={c.key} name={c.name} size={size} />
        {low && <span className="low-mark" aria-hidden="true" />}
      </Link>
    </li>
  );
});

interface Props {
  champs: Champion[];
  role: Role | null;
  setRole: (r: Role | null) => void;
  metricId: MetricId;
  setMetric: (m: MetricId) => void;
}

export function TierList({ champs, role, setRole, metricId, setMetric }: Props) {
  const { data } = useData();
  const metric = METRICS.find((m) => m.id === metricId) ?? METRICS[0]!;
  const narrow = useMediaQuery('(max-width: 640px)');
  const size = narrow ? 36 : 44;
  const { rows, missing } = useMemo(() => buildTiers(champs, metric), [champs, metric]);
  const total = rows.reduce((a, r) => a + r.items.length, 0);
  const [tip, setTip] = useState<{ r: Ranked; anchor: TipAnchor } | null>(null);
  const onHover = useCallback((r: Ranked | null, el: Element | null) => {
    setTip(r && el ? { r, anchor: anchorOf(el) } : null);
  }, []);

  return (
    <section className="section container" aria-labelledby="tier-h">
      <div className="section-head">
        <div>
          <h2 id="tier-h">{role ? `${ROLE_LABEL[role]} tier list` : 'Mastery tier list'}</h2>
          <p>{metric.describe(data.meta)}</p>
        </div>
        <Segmented
          label="Tier list metric"
          options={METRICS.map((m) => ({ id: m.id, label: m.label }))}
          value={metric.id}
          onChange={setMetric}
        />
      </div>
      <div className="tier-controls">
        <RoleFilter value={role} onChange={setRole} />
        <span className="tier-legend muted">
          <span className="low-mark is-inline" aria-hidden="true" /> few games, sorted last
        </span>
      </div>
      <div className="tiers">
        {rows.map((row) => (
          <div className="tier-row" key={row.tier.id}>
            <div className="tier-label" style={{ background: row.tier.color }}>
              <span>{row.tier.id}</span>
            </div>
            <div className="tier-body">
              {row.items.length ? (
                <ul className="tier-icons" aria-label={`${row.tier.id} tier`}>
                  {row.items.map((r) => (
                    <TierIcon key={r.champ.key} r={r} size={size} onHover={onHover} />
                  ))}
                </ul>
              ) : (
                <span className="faint tier-empty">—</span>
              )}
              {row.items.length > 0 && (
                <span className="tier-range num faint" aria-hidden="true">
                  {fmtMetric(metric, minVal(row.items))} to {fmtMetric(metric, maxVal(row.items))}
                </span>
              )}
            </div>
          </div>
        ))}
      </div>
      {missing.length > 0 && (
        <p className="tier-missing muted">
          Not enough games yet: {missing.map((c) => c.name).join(', ')}.
        </p>
      )}
      <Tooltip anchor={tip?.anchor ?? null}>{tip && <ChampTipBody r={tip.r} metric={metric} total={total} />}</Tooltip>
    </section>
  );
}

export const fmtMetric = (metric: MetricDef, v: number | null) => (metric.isDelta ? fmtPP(v) : fmtPct(v));

function minVal(items: Ranked[]): number | null {
  let m: number | null = null;
  for (const r of items) if (r.v.value !== null && (m === null || r.v.value < m)) m = r.v.value;
  return m;
}
function maxVal(items: Ranked[]): number | null {
  let m: number | null = null;
  for (const r of items) if (r.v.value !== null && (m === null || r.v.value > m)) m = r.v.value;
  return m;
}
