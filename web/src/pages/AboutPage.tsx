import { useData } from '../data/DataContext';
import { useDocumentTitle } from '../lib/hooks';
import { fmtDate, fmtDateRange, fmtInt, fmtPct } from '../lib/format';
import { highLabel, lowLabel, TIERS } from '../lib/metrics';
import { ROLE_MIN_SHARE } from '../lib/champ';

const PLATFORM_NAMES: Record<string, string> = {
  BR1: 'Brazil',
  EUN1: 'EU Nordic & East',
  EUW1: 'EU West',
  JP1: 'Japan',
  KR: 'Korea',
  LA1: 'Latin America North',
  LA2: 'Latin America South',
  ME1: 'Middle East',
  NA1: 'North America',
  OC1: 'Oceania',
  RU: 'Russia',
  SG2: 'Southeast Asia',
  TR1: 'Türkiye',
  TW2: 'Taiwan',
  VN2: 'Vietnam',
};

const titleCase = (s: string) => s.charAt(0) + s.slice(1).toLowerCase();

function DataTable({ title, rows, total }: { title: string; rows: { name: string; games: number }[]; total: number }) {
  return (
    <div className="panel about-table">
      <h3>{title}</h3>
      {rows.length === 0 ? (
        <p className="muted">No data.</p>
      ) : (
        <table>
          <thead>
            <tr>
              <th scope="col" className="label">
                {title.replace(/^By /, '')}
              </th>
              <th scope="col" className="label num">
                Games
              </th>
              <th scope="col" className="label num">
                Share
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.name}>
                <th scope="row">{r.name}</th>
                <td className="num">{fmtInt(r.games)}</td>
                <td className="num">
                  <span className="share-bar" aria-hidden="true">
                    <span style={{ width: `${total ? (r.games / total) * 100 : 0}%` }} />
                  </span>
                  {total ? fmtPct(r.games / total, 0) : '—'}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

export function AboutPage() {
  useDocumentTitle('About the data');
  const { data } = useData();
  const m = data.meta;
  const tierPct = (i: number) => {
    const up = TIERS[i]!.upTo;
    const down = i === 0 ? 0 : TIERS[i - 1]!.upTo;
    return `${Math.round((up - down) * 100)}%`;
  };

  return (
    <div className="container about">
      <header className="about-head">
        <h1>How the numbers are made</h1>
        <p className="hero-lede">
          Every win rate on this site comes from our own sample of {m.queue} games, each player tagged with exactly how
          many mastery points they had on their champion when the game started.
        </p>
      </header>

      <div className="about-grid">
        <article className="prose">
          <h2>Collecting games while they are live</h2>
          <ol className="steps">
            <li>
              <b>Find a live game.</b> The crawler looks for players who are in a {m.queue} game right now (Riot’s
              spectator API).
            </li>
            <li>
              <b>Look up mastery during the game.</b> All ten players’ mastery on the champion they are playing is
              fetched while the game is still running, so it is the exact value from before the game. If Riot says the
              player has never played the champion, that is a genuine first game: 0 mastery.
            </li>
            <li>
              <b>Throw out stale lookups.</b> If the mastery record says the champion was last played after the game
              began, the snapshot already includes this game and is discarded.
            </li>
            <li>
              <b>Fetch the result afterwards.</b> Once the game is over, the outcome, role and patch come from the
              match history API (match-v5).
            </li>
            <li>
              <b>Snowball.</b> The ten players are checked again a few minutes later, since people tend to queue again,
              which keeps a steady stream of live games coming in.
            </li>
          </ol>

          <h2>Why live lookups matter</h2>
          <p>
            The easy way to build this chart is to download finished matches and look up each player’s mastery
            afterwards. That number is too high in a way that is not random: it includes the points earned in that very
            game (winners earn more) and in every game played since. Players who win their first games on a champion
            keep playing it and quickly leave the low-mastery bins, while players who lose stay there. The result is a
            curve where new players look worse than they really are. Looking mastery up during the game removes that
            bias.
          </p>

          <h2>The model</h2>
          <p>{m.method}</p>

          <h2>What each number means</h2>
          <dl className="defs">
            <dt>Overall win rate</dt>
            <dd>Raw share of games won across every mastery level, with a 95% Wilson interval.</dd>
            <dt>First game</dt>
            <dd>Model estimate of the win rate when the player had 0 mastery before the game, their genuine first game.</dd>
            <dt>Low mastery</dt>
            <dd>
              Model estimate for players with {lowLabel(m)} mastery, first games included. The champion’s curve is averaged
              over how mastery is spread across all players, so champions are compared on equal terms.
            </dd>
            <dt>High mastery</dt>
            <dd>The same estimate for players with {highLabel(m)} mastery.</dd>
            <dt>Mastery payoff</dt>
            <dd>High-mastery win rate minus low-mastery win rate, in percentage points (pp).</dd>
            <dt>Breakeven</dt>
            <dd>
              The lowest mastery at which the fitted curve reaches 50%. “From the start” means it is already at 50% at{' '}
              {Math.round((m.curveGrid[0] ?? 1000) / 1000)}k; “never” means it stays below 50% up to{' '}
              {Math.round((m.curveGrid[m.curveGrid.length - 1] ?? 2e6) / 1e6)}M.
            </dd>
            <dt>Pick rate and ban rate</dt>
            <dd>Share of sampled games in which the champion was picked, or banned by either team.</dd>
            <dt>Raw bins</dt>
            <dd>
              Plain win rate inside each mastery bin with a 95% Wilson interval. The fitted curve smooths across bins and
              pulls champions with few games toward the average shape.
            </dd>
            <dt>Tier list</dt>
            <dd>
              Champions are ranked by the chosen metric within the current role filter and cut by rank:{' '}
              {TIERS.map((t, i) => `${t.id} ${tierPct(i)}`).join(', ')}. A champion counts for a role when at least{' '}
              {Math.round(ROLE_MIN_SHARE * 100)}% of its games are played there.
            </dd>
            <dt>Confidence</dt>
            <dd>Based on the number of games. Low-confidence champions are dimmed and left out of the leaderboards.</dd>
          </dl>

          <h2>Caveats</h2>
          <ul className="caveats">
            <li>
              <b>Mastery is not skill.</b> Points pile up with games played, won or lost, and include normals, ARAM and
              other modes.
            </li>
            <li>
              <b>Players choose their champions.</b> People who stick with a champion for hundreds of games are the ones
              who enjoy it and do well on it, so high-mastery groups are self-selected. The curve shows who wins, not
              what practice alone would do for you.
            </li>
            <li>
              <b>Skill level mix.</b> Games come from many ranks. Rank is only known approximately, so a champion
              popular in one bracket carries that bracket’s average into its numbers.
            </li>
            <li>
              <b>Sample sizes.</b> Rare champions and rare mastery levels have wide intervals. The model leans on the
              all-champion shape when data is thin; check the band and the game counts.
            </li>
            <li>
              <b>Patches.</b> Balance changes move win rates. The data spans the patches listed below.
            </li>
          </ul>
        </article>

        <aside className="about-side">
          <div className="panel about-facts">
            <h3>Dataset</h3>
            <dl>
              <dt>Games</dt>
              <dd className="num">{fmtInt(m.games)}</dd>
              <dt>Player samples</dt>
              <dd className="num">{fmtInt(m.samples)}</dd>
              <dt>Dates</dt>
              <dd>{fmtDateRange(m.firstGameAt, m.lastGameAt)}</dd>
              <dt>Queue</dt>
              <dd>{m.queue}</dd>
              <dt>Generated</dt>
              <dd>{fmtDate(m.generatedAt)}</dd>
              <dt>Data Dragon</dt>
              <dd className="num">{m.ddragonVersion}</dd>
              {m.synthetic && (
                <>
                  <dt>Status</dt>
                  <dd>Synthetic preview data</dd>
                </>
              )}
            </dl>
          </div>
          <DataTable
            title="By patch"
            rows={(m.patches ?? []).map((p) => ({ name: p.patch, games: p.games }))}
            total={m.games}
          />
          <DataTable
            title="By region"
            rows={(m.platforms ?? []).map((p) => ({ name: PLATFORM_NAMES[p.platform] ?? p.platform, games: p.games }))}
            total={m.games}
          />
          <DataTable
            title="By rank"
            rows={(m.tiers ?? []).map((t) => ({ name: t.tier === 'UNKNOWN' ? 'Unknown' : titleCase(t.tier), games: t.games }))}
            total={m.games}
          />
        </aside>
      </div>
    </div>
  );
}
