import { useMemo } from 'react';
import { Link } from 'react-router-dom';
import type { Champion, Meta, Role } from '../../types';
import { useData } from '../../data/DataContext';
import { ChampIcon } from '../../components/ChampIcon';
import { fmtPct, fmtPP } from '../../lib/format';
import { deltaColor, wrColor } from '../../lib/color';
import { hasData, ROLE_LABEL } from '../../lib/champ';
import { highLabel, lowLabel } from '../../lib/metrics';

interface Board {
  id: string;
  title: string;
  blurb: (m: Meta) => string;
  value: (c: Champion) => number | null;
  dir: 'desc' | 'asc';
  isDelta?: boolean;
  secondary: (c: Champion) => { label: string; text: string; color?: string | undefined };
}

const BOARDS: Board[] = [
  {
    id: 'first',
    title: 'Best first-time picks',
    blurb: () => 'Highest win rate in a genuine first game.',
    value: (c) => c.firstGame?.wr ?? null,
    dir: 'desc',
    secondary: (c) => ({ label: 'overall', text: fmtPct(c.wr) }),
  },
  {
    id: 'pickup',
    title: 'Easiest to pick up',
    blurb: (m) => `Highest win rate with ${lowLabel(m)} mastery.`,
    value: (c) => c.low?.wr ?? null,
    dir: 'desc',
    secondary: (c) => ({ label: 'mastered', text: fmtPct(c.high?.wr) }),
  },
  {
    id: 'payoff',
    title: 'Biggest mastery payoff',
    blurb: (m) => `Largest gain from ${lowLabel(m)} to ${highLabel(m)} mastery.`,
    value: (c) => c.delta,
    dir: 'desc',
    isDelta: true,
    secondary: (c) => ({ label: 'from', text: `${fmtPct(c.low?.wr)} → ${fmtPct(c.high?.wr)}` }),
  },
  {
    id: 'onetrick',
    title: 'Best one-trick picks',
    blurb: (m) => `Highest win rate with ${highLabel(m)} mastery.`,
    value: (c) => c.high?.wr ?? null,
    dir: 'desc',
    secondary: (c) => ({ label: 'payoff', text: fmtPP(c.delta), color: deltaColor(c.delta) }),
  },
  {
    id: 'hardest',
    title: 'Hardest to learn',
    blurb: (m) => `Lowest win rate with ${lowLabel(m)} mastery.`,
    value: (c) => c.low?.wr ?? null,
    dir: 'asc',
    secondary: (c) => ({ label: 'mastered', text: fmtPct(c.high?.wr) }),
  },
];

const N = 8;

export function Leaderboards({ champs, role }: { champs: Champion[]; role: Role | null }) {
  const { data } = useData();
  const pool = useMemo(() => champs.filter((c) => c.confidence !== 'low' && hasData(c)), [champs]);
  const boards = useMemo(
    () =>
      BOARDS.map((b) => {
        const rows = pool
          .map((c) => ({ c, v: b.value(c) }))
          .filter((r): r is { c: Champion; v: number } => typeof r.v === 'number' && Number.isFinite(r.v))
          .sort((a, z) => (b.dir === 'desc' ? z.v - a.v : a.v - z.v))
          .slice(0, N);
        return { b, rows };
      }),
    [pool],
  );

  return (
    <section className="section container" aria-labelledby="lb-h">
      <div className="section-head">
        <div>
          <h2 id="lb-h">Leaderboards{role ? ` for ${ROLE_LABEL[role]}` : ''}</h2>
          <p>Top {N} in each category, among champions with enough games for a stable estimate.</p>
        </div>
      </div>
      <div className="boards">
        {boards.map(({ b, rows }) => (
          <article className="panel board" key={b.id} aria-labelledby={`lb-${b.id}`}>
            <header>
              <h3 id={`lb-${b.id}`}>{b.title}</h3>
              <p className="muted">{b.blurb(data.meta)}</p>
            </header>
            {rows.length === 0 ? (
              <p className="empty">Not enough games yet.</p>
            ) : (
              <ol className="board-list">
                {rows.map(({ c, v }, i) => {
                  const sec = b.secondary(c);
                  return (
                    <li key={c.key}>
                      <Link to={`/champion/${c.key}`} className="board-row">
                        <span className="board-rank num">{i + 1}</span>
                        <ChampIcon champKey={c.key} name={c.name} size={30} />
                        <span className="board-name">
                          <span>{c.name}</span>
                          <span className="board-sec num">
                            {sec.label} <span style={{ color: sec.color }}>{sec.text}</span>
                          </span>
                        </span>
                        <span className="board-val num" style={{ color: b.isDelta ? deltaColor(v) : wrColor(v) }}>
                          {b.isDelta ? fmtPP(v) : fmtPct(v)}
                        </span>
                      </Link>
                    </li>
                  );
                })}
              </ol>
            )}
          </article>
        ))}
      </div>
    </section>
  );
}
