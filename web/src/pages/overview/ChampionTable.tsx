import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import type { Champion, Role } from '../../types';
import { useData } from '../../data/DataContext';
import { ChampIcon } from '../../components/ChampIcon';
import { RoleFilter, RolePills } from '../../components/Controls';
import { Sparkline } from '../../components/Sparkline';
import { fmtInt, fmtMastery, fmtPct, fmtPP, fmtRate } from '../../lib/format';
import { deltaColor, wrColor } from '../../lib/color';
import { hasData, normalize } from '../../lib/champ';
import { highLabel, lowLabel } from '../../lib/metrics';

type SortKey = 'name' | 'n' | 'wr' | 'pick' | 'ban' | 'first' | 'low' | 'high' | 'delta' | 'breakeven';

interface Col {
  key: SortKey;
  label: string;
  title?: string;
  get: (c: Champion) => number | string | null;
  defaultDir: 'asc' | 'desc';
}

const breakevenSort = (c: Champion): number | null => {
  if (!hasData(c)) return null;
  if (c.breakeven === null) return Number.POSITIVE_INFINITY;
  return c.breakeven;
};

export function ChampionTable({ champs, role, setRole }: { champs: Champion[]; role: Role | null; setRole: (r: Role | null) => void }) {
  const { data, champions: all } = useData();
  const meta = data.meta;
  const [q, setQ] = useState('');
  const [sort, setSort] = useState<{ key: SortKey; dir: 'asc' | 'desc' }>({ key: 'n', dir: 'desc' });

  const cols: Col[] = useMemo(
    () => [
      { key: 'name', label: 'Champion', get: (c) => c.name, defaultDir: 'asc' },
      { key: 'n', label: 'Games', get: (c) => (hasData(c) ? c.n : null), defaultDir: 'desc' },
      { key: 'wr', label: 'Win rate', get: (c) => (hasData(c) ? c.wr : null), defaultDir: 'desc' },
      { key: 'pick', label: 'Pick', title: 'Pick rate', get: (c) => (hasData(c) ? c.pickRate : null), defaultDir: 'desc' },
      { key: 'ban', label: 'Ban', title: 'Ban rate', get: (c) => c.banRate ?? null, defaultDir: 'desc' },
      { key: 'first', label: 'First game', get: (c) => c.firstGame?.wr ?? null, defaultDir: 'desc' },
      { key: 'low', label: 'Low', title: `Win rate with ${lowLabel(meta)} mastery`, get: (c) => c.low?.wr ?? null, defaultDir: 'desc' },
      { key: 'high', label: 'High', title: `Win rate with ${highLabel(meta)} mastery`, get: (c) => c.high?.wr ?? null, defaultDir: 'desc' },
      { key: 'delta', label: 'Payoff', title: 'High minus low mastery win rate', get: (c) => c.delta, defaultDir: 'desc' },
      { key: 'breakeven', label: 'Breakeven', title: 'Mastery where the fitted curve reaches 50%', get: breakevenSort, defaultDir: 'asc' },
    ],
    [meta],
  );

  const rows = useMemo(() => {
    const nq = normalize(q);
    const filtered = nq ? champs.filter((c) => normalize(c.name).includes(nq) || normalize(c.key).includes(nq)) : champs;
    const col = cols.find((c) => c.key === sort.key) ?? cols[0]!;
    const mul = sort.dir === 'asc' ? 1 : -1;
    return [...filtered].sort((a, b) => {
      const va = col.get(a);
      const vb = col.get(b);
      if (va === null && vb === null) return a.name.localeCompare(b.name);
      if (va === null) return 1; // missing values always last
      if (vb === null) return -1;
      if (typeof va === 'string' && typeof vb === 'string') return va.localeCompare(vb) * mul;
      return ((va as number) - (vb as number)) * mul || a.name.localeCompare(b.name);
    });
  }, [champs, q, sort, cols]);

  const onSort = (key: SortKey) => {
    setSort((s) => {
      if (s.key === key) return { key, dir: s.dir === 'asc' ? 'desc' : 'asc' };
      const col = cols.find((c) => c.key === key);
      return { key, dir: col?.defaultDir ?? 'desc' };
    });
  };

  return (
    <section className="section container" aria-labelledby="table-h">
      <div className="section-head">
        <div>
          <h2 id="table-h">All champions</h2>
          <p>
            Low and high use {lowLabel(meta)} and {highLabel(meta)} mastery. Payoff is the difference in percentage
            points. Breakeven is the mastery where the fitted curve reaches 50%.
          </p>
        </div>
      </div>
      <div className="table-tools">
        <div className="table-filter">
          <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true">
            <circle cx="7" cy="7" r="5" fill="none" stroke="currentColor" strokeWidth="1.6" />
            <path d="M11 11l3.2 3.2" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
          </svg>
          <input
            type="search"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Filter by name"
            aria-label="Filter champions by name"
          />
        </div>
        <RoleFilter value={role} onChange={setRole} />
        <span className="muted table-count num">
          {rows.length} of {all.length}
        </span>
      </div>
      <div className="panel table-wrap" tabIndex={0} role="region" aria-labelledby="table-h">
        <table className="ctable">
          <thead>
            <tr>
              {cols.map((c) => (
                <th
                  key={c.key}
                  scope="col"
                  aria-sort={sort.key === c.key ? (sort.dir === 'asc' ? 'ascending' : 'descending') : 'none'}
                  className={c.key === 'name' ? 'col-name' : 'col-num'}
                >
                  <button type="button" onClick={() => onSort(c.key)} title={c.title}>
                    {c.label}
                    <span className="sort-ind" aria-hidden="true">
                      {sort.key === c.key ? (sort.dir === 'asc' ? '▲' : '▼') : ''}
                    </span>
                  </button>
                </th>
              ))}
              <th scope="col" className="col-spark">
                <span className="th-static">Curve</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((c) => {
              const ok = hasData(c);
              const lowN = c.confidence === 'low';
              return (
                <tr key={c.key} className={lowN ? 'is-low' : undefined}>
                  <th scope="row" className="col-name">
                    <Link to={`/champion/${c.key}`} className="ct-champ">
                      <ChampIcon champKey={c.key} name={c.name} size={30} />
                      <span className="ct-name">
                        <span>{c.name}</span>
                        {ok ? <RolePills champ={c} max={2} /> : <span className="faint ct-nodata">Not enough games yet</span>}
                      </span>
                    </Link>
                  </th>
                  <td className="num">{ok ? fmtInt(c.n) : '—'}</td>
                  <td className="num" style={{ color: ok ? wrColor(c.wr) : undefined }}>
                    {ok ? fmtPct(c.wr) : '—'}
                  </td>
                  <td className="num">{ok ? fmtRate(c.pickRate) : '—'}</td>
                  <td className="num">{fmtRate(c.banRate)}</td>
                  <td className="num" style={{ color: wrColor(c.firstGame?.wr) }}>
                    {fmtPct(c.firstGame?.wr)}
                  </td>
                  <td className="num" style={{ color: wrColor(c.low?.wr) }}>
                    {fmtPct(c.low?.wr)}
                  </td>
                  <td className="num" style={{ color: wrColor(c.high?.wr) }}>
                    {fmtPct(c.high?.wr)}
                  </td>
                  <td className="num" style={{ color: deltaColor(c.delta) }}>
                    {fmtPP(c.delta)}
                  </td>
                  <td className="num">
                    {!ok ? '—' : c.breakeven === null ? <span className="faint">never</span> : c.breakeven === 0 ? <span className="faint">from start</span> : fmtMastery(c.breakeven)}
                  </td>
                  <td className="col-spark">
                    {ok ? <Sparkline curve={c.curve} label={`${c.name}: ${fmtPct(c.curve[0]?.wr)} at 1k to ${fmtPct(c.curve[c.curve.length - 1]?.wr)} at 2M mastery`} /> : <span className="faint">—</span>}
                  </td>
                </tr>
              );
            })}
            {rows.length === 0 && (
              <tr>
                <td colSpan={11} className="empty">
                  No champion matches “{q}”.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
