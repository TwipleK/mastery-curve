import type { Champion } from '../../types';
import { useData } from '../../data/DataContext';
import { fmtInt, fmtInterval, fmtPct, fmtPP } from '../../lib/format';
import { deltaColor, wrColor } from '../../lib/color';

export function BinTable({ champ }: { champ: Champion }) {
  const { data } = useData();
  const bins = data.meta.bins;
  const total = (champ.bins ?? []).reduce((a, b) => a + (b?.n ?? 0), 0);
  return (
    <section className="section" aria-labelledby="bins-h">
      <div className="section-head">
        <div>
          <h2 id="bins-h">By mastery bin</h2>
          <p>
            Raw counts and win rates per bin, the model estimate for the same bin, and how it compares with all
            champions pooled.
          </p>
        </div>
      </div>
      <div className="panel table-wrap is-static" tabIndex={0} role="region" aria-labelledby="bins-h">
        <table className="ctable btable">
          <thead>
            <tr>
              <th scope="col" className="col-name">
                <span className="th-static" style={{ justifyContent: 'flex-start' }}>Mastery</span>
              </th>
              <th scope="col"><span className="th-static">Games</span></th>
              <th scope="col"><span className="th-static">Share</span></th>
              <th scope="col"><span className="th-static">Raw win rate</span></th>
              <th scope="col"><span className="th-static">95% interval</span></th>
              <th scope="col"><span className="th-static">Model</span></th>
              <th scope="col"><span className="th-static">vs. all champions</span></th>
            </tr>
          </thead>
          <tbody>
            {bins.map((bin, i) => {
              const b = champ.bins?.[i];
              const g = data.global.bins?.[i];
              const n = b?.n ?? 0;
              const diff = b?.wrAdj != null && g?.wrAdj != null ? b.wrAdj - g.wrAdj : null;
              return (
                <tr key={bin.label} className={n > 0 && n < 30 ? 'is-low' : undefined}>
                  <th scope="row" className="col-name">
                    {bin.label}
                  </th>
                  <td className="num">{fmtInt(n)}</td>
                  <td className="num">{total ? fmtPct(n / total) : '—'}</td>
                  <td className="num" style={{ color: wrColor(b?.wr) }}>
                    {n > 0 ? fmtPct(b?.wr) : '—'}
                  </td>
                  <td className="num faint">{n > 0 ? fmtInterval(b?.lo95, b?.hi95) : '—'}</td>
                  <td className="num" style={{ color: wrColor(b?.wrAdj) }}>
                    {fmtPct(b?.wrAdj)}
                  </td>
                  <td className="num" style={{ color: deltaColor(diff, 0.04) }}>
                    {fmtPP(diff)}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}
