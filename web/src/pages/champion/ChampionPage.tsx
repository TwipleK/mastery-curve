import { useCallback, useMemo } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import type { Champion } from '../../types';
import { useData } from '../../data/DataContext';
import { ChampIcon } from '../../components/ChampIcon';
import { ChampionSearch } from '../../components/ChampionSearch';
import { RolePills } from '../../components/Controls';
import { useDocumentTitle } from '../../lib/hooks';
import { resolveChampion } from '../../lib/search';
import { hasData } from '../../lib/champ';
import { SERIES } from '../../lib/color';
import { fmtMastery } from '../../lib/format';
import { MasteryChart } from './MasteryChart';
import { StatCards } from './StatCards';
import { BinTable } from './BinTable';

const MAX_COMPARE = 3;

function useCompare(main: Champion | undefined): [Champion[], (next: Champion[]) => void] {
  const { search } = useData();
  const [params, setParams] = useSearchParams();
  const raw = params.get('vs') ?? '';
  const list = useMemo(() => {
    const out: Champion[] = [];
    for (const part of raw.split(',')) {
      const c = part.trim() ? resolveChampion(search, part.trim()) : undefined;
      if (c && c.key !== main?.key && !out.some((o) => o.key === c.key)) out.push(c);
      if (out.length >= MAX_COMPARE) break;
    }
    return out;
  }, [raw, search, main?.key]);
  const set = useCallback(
    (next: Champion[]) =>
      setParams(
        (prev) => {
          const p = new URLSearchParams(prev);
          if (next.length) p.set('vs', next.map((c) => c.key).join(','));
          else p.delete('vs');
          return p;
        },
        { replace: true, preventScrollReset: true },
      ),
    [setParams],
  );
  return [list, set];
}

function NotFoundChamp({ query }: { query: string }) {
  return (
    <div className="container">
      <div className="panel error-box">
        <h2>No champion called “{query}”</h2>
        <p className="muted" style={{ margin: '8px 0 16px' }}>
          Check the spelling or pick one from the search box above.
        </p>
        <Link to="/champions" className="btn">
          Browse all champions
        </Link>
      </div>
    </div>
  );
}

export function ChampionPage() {
  const { key = '' } = useParams();
  const { search, champions } = useData();
  const champ = useMemo(() => resolveChampion(search, key), [search, key]);
  const [compares, setCompares] = useCompare(champ);
  useDocumentTitle(champ ? `${champ.name} win rate by mastery` : 'Champion not found');

  if (!champ) return <NotFoundChamp query={decodeURIComponent(key)} />;

  const idx = champions.findIndex((c) => c.key === champ.key);
  const prev = champions[(idx - 1 + champions.length) % champions.length]!;
  const next = champions[(idx + 1) % champions.length]!;
  const ok = hasData(champ);
  const vsQuery = compares.length ? `?vs=${compares.map((c) => c.key).join(',')}` : '';

  return (
    <div className="container champ-page">
      <header className="champ-head">
        <ChampIcon champKey={champ.key} name={champ.name} size={72} eager />
        <div className="champ-id">
          <h1>{champ.name}</h1>
          <p className="champ-title">{champ.title}</p>
          <div className="champ-tags">
            <RolePills champ={champ} />
            {champ.tags?.map((t) => (
              <span key={t} className="pill pill-tag">
                {t}
              </span>
            ))}
            {ok && isFinite(champ.medianMastery) && champ.medianMastery > 0 && (
              <span className="champ-median muted">Median player has {fmtMastery(champ.medianMastery)} mastery</span>
            )}
          </div>
        </div>
        <nav className="champ-nav" aria-label="Other champions">
          <Link to={`/champion/${prev.key}${vsQuery}`} className="btn btn-ghost btn-sm" aria-label={`Previous: ${prev.name}`}>
            <span aria-hidden="true">‹</span> {prev.name}
          </Link>
          <Link to={`/champion/${next.key}${vsQuery}`} className="btn btn-ghost btn-sm" aria-label={`Next: ${next.name}`}>
            {next.name} <span aria-hidden="true">›</span>
          </Link>
        </nav>
      </header>

      <StatCards champ={champ} />

      <section className="panel chart-panel" aria-labelledby="chart-h">
        <div className="chart-head">
          <div>
            <h2 id="chart-h">Win rate by mastery</h2>
            <p className="muted">
              Mastery points on this champion before the game started. The line is the fitted model with its 95% band;
              dots are the raw win rate in each mastery bin.
            </p>
          </div>
          <div className="compare">
            <span className="label">Compare</span>
            <ul className="compare-chips">
              {compares.map((c, i) => (
                <li key={c.key} className="compare-chip">
                  <span className="compare-key" style={{ background: SERIES[(i + 1) % SERIES.length] }} aria-hidden="true" />
                  <ChampIcon champKey={c.key} name={c.name} size={20} />
                  <Link to={`/champion/${c.key}`}>{c.name}</Link>
                  <button
                    type="button"
                    aria-label={`Remove ${c.name} from comparison`}
                    onClick={() => setCompares(compares.filter((x) => x.key !== c.key))}
                  >
                    ×
                  </button>
                </li>
              ))}
            </ul>
            {compares.length < MAX_COMPARE && (
              <ChampionSearch
                compact
                className="compare-search"
                placeholder={compares.length ? 'Add another' : 'Add a champion'}
                ariaLabel="Add a champion to compare"
                exclude={[champ.key, ...compares.map((c) => c.key)]}
                onSelect={(c) => setCompares([...compares, c].slice(0, MAX_COMPARE))}
              />
            )}
          </div>
        </div>
        {ok ? (
          <MasteryChart champ={champ} compares={compares} />
        ) : (
          <div className="empty nodata">
            <p>Not enough games yet for {champ.name}.</p>
            <p className="faint">The curve appears once the crawler has collected games on this champion.</p>
          </div>
        )}
      </section>

      {ok && <BinTable champ={champ} />}
    </div>
  );
}
