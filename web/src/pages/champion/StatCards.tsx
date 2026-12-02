import type { ReactNode } from 'react';
import type { Champion, RangeStat } from '../../types';
import { useData } from '../../data/DataContext';
import { fmtInt, fmtMastery, fmtPct, fmtPM, fmtPP, fmtRate } from '../../lib/format';
import { deltaColor, wrColor } from '../../lib/color';
import { hasData } from '../../lib/champ';
import { highLabel, lowLabel, wilson } from '../../lib/metrics';

/** Below this many games in a range the value is shown, but greyed out. */
const TINY_N = 100;

function Card({
  label,
  value,
  pm,
  color,
  sub,
  tiny,
}: {
  label: string;
  value: string;
  pm?: string;
  color?: string | undefined;
  sub: ReactNode;
  tiny?: boolean;
}) {
  return (
    <div className={`stat-card${tiny ? ' is-tiny' : ''}`}>
      <div className="label">{label}</div>
      <div className="stat-value">
        <span style={{ color: tiny ? undefined : color }}>{value}</span>
        {pm && <span className="stat-pm num">{pm}</span>}
      </div>
      <div className="stat-sub">{sub}</div>
    </div>
  );
}

function rangeCard(label: string, r: RangeStat | undefined, range: string) {
  const n = r?.n ?? 0;
  const tiny = n < TINY_N;
  return (
    <Card
      label={label}
      value={fmtPct(r?.wr)}
      pm={fmtPM(r?.lo95, r?.hi95)}
      color={wrColor(r?.wr)}
      tiny={tiny && r?.wr != null}
      sub={
        <>
          {range}, <span className="num">{fmtInt(n)}</span> {n === 1 ? 'game' : 'games'}
          {tiny && r?.wr != null && <span className="faint"> (few games, model leans on the average)</span>}
        </>
      }
    />
  );
}

export function StatCards({ champ }: { champ: Champion }) {
  const { data } = useData();
  const meta = data.meta;
  const ok = hasData(champ);
  const ci = ok ? wilson(champ.wins, champ.n) : null;
  const be = champ.breakeven;

  let beValue = '—';
  let beSub: ReactNode = 'Not enough games yet';
  if (ok) {
    if (be === null) {
      beValue = 'Never';
      beSub = 'The fitted curve never reaches 50%';
    } else if (be === 0) {
      beValue = 'From the start';
      beSub = 'Above 50% from the first games';
    } else {
      beValue = `~${fmtMastery(be)}`;
      beSub = `Reaches 50% at ~${fmtMastery(be)} mastery`;
    }
  }

  return (
    <section className="stat-grid" aria-label="Key numbers">
      <Card
        label="Overall win rate"
        value={ok ? fmtPct(champ.wr) : '—'}
        pm={ci ? fmtPM(ci[0], ci[1]) : undefined}
        color={ok ? wrColor(champ.wr) : undefined}
        tiny={ok && champ.n < TINY_N}
        sub={
          ok ? (
            <>
              <span className="num">{fmtInt(champ.n)}</span> games, pick <span className="num">{fmtRate(champ.pickRate)}</span>, ban{' '}
              <span className="num">{fmtRate(champ.banRate)}</span>
            </>
          ) : (
            'Not enough games yet'
          )
        }
      />
      {rangeCard('First game', champ.firstGame, '0 mastery')}
      {rangeCard('Low mastery', champ.low, lowLabel(meta))}
      {rangeCard('High mastery', champ.high, highLabel(meta))}
      <Card
        label="Mastery payoff"
        value={fmtPP(champ.delta)}
        color={deltaColor(champ.delta)}
        sub={
          champ.delta !== null ? (
            <>
              <span className="num">{fmtPct(champ.low?.wr)}</span> → <span className="num">{fmtPct(champ.high?.wr)}</span> from low to high
            </>
          ) : (
            'Not enough games yet'
          )
        }
      />
      <Card label="Breakeven" value={beValue} sub={beSub} />
    </section>
  );
}
