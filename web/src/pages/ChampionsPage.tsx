import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { useData } from '../data/DataContext';
import { ChampIcon } from '../components/ChampIcon';
import { RoleFilter } from '../components/Controls';
import { useDocumentTitle, useRoleParam } from '../lib/hooks';
import { hasData, normalize, playsRole } from '../lib/champ';
import { searchChampions } from '../lib/search';
import { fmtPct, fmtPP } from '../lib/format';
import { deltaColor, wrColor } from '../lib/color';

export function ChampionsPage() {
  useDocumentTitle('Champions');
  const { champions, search } = useData();
  const [role, setRole] = useRoleParam();
  const [q, setQ] = useState('');

  const list = useMemo(() => {
    const base = champions.filter((c) => playsRole(c, role));
    if (!normalize(q)) return base;
    const hits = new Set(searchChampions(search, q, 400).map((c) => c.key));
    return base.filter((c) => hits.has(c.key));
  }, [champions, role, q, search]);

  return (
    <div className="container">
      <section className="section" style={{ marginTop: 44 }} aria-labelledby="champs-h">
        <div className="section-head">
          <div>
            <h1 id="champs-h" style={{ fontSize: 'clamp(28px, 5vw, 38px)' }}>
              Champions
            </h1>
            <p>Pick a champion to see its full mastery curve. The small numbers are overall win rate and mastery payoff.</p>
          </div>
        </div>
        <div className="table-tools">
          <div className="table-filter">
            <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true">
              <circle cx="7" cy="7" r="5" fill="none" stroke="currentColor" strokeWidth="1.6" />
              <path d="M11 11l3.2 3.2" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
            </svg>
            <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Filter by name or nickname" aria-label="Filter champions" />
          </div>
          <RoleFilter value={role} onChange={setRole} />
          <span className="muted table-count num">
            {list.length} of {champions.length}
          </span>
        </div>
        {list.length === 0 ? (
          <p className="panel empty">No champion matches “{q}”.</p>
        ) : (
          <ul className="cgrid">
            {list.map((c) => {
              const ok = hasData(c);
              return (
                <li key={c.key}>
                  <Link to={`/champion/${c.key}`} className={`cgrid-card${ok ? '' : ' is-nodata'}`}>
                    <ChampIcon champKey={c.key} name={c.name} size={40} />
                    <span style={{ minWidth: 0 }}>
                      <span className="nm" style={{ display: 'block' }}>
                        {c.name}
                      </span>
                      {ok ? (
                        <span className="sub">
                          <span style={{ color: wrColor(c.wr) }}>{fmtPct(c.wr)}</span>{' '}
                          <span style={{ color: deltaColor(c.delta) }}>{fmtPP(c.delta)}</span>
                        </span>
                      ) : (
                        <span className="sub">Not enough games yet</span>
                      )}
                    </span>
                  </Link>
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </div>
  );
}
