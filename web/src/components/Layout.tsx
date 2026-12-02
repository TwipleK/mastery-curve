import type { ReactNode } from 'react';
import { NavLink, useNavigate } from 'react-router-dom';
import { useDataState } from '../data/DataContext';
import { ChampionSearch } from './ChampionSearch';
import { fmtDate } from '../lib/format';

/** Logo mark: a rising log-shaped curve inside a rounded square. */
export function LogoMark({ size = 26 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 28 28" aria-hidden="true">
      <rect x="0.5" y="0.5" width="27" height="27" rx="8" fill="#1b1b1b" stroke="#333336" />
      <path d="M6 20.5 C 9 20.5, 10 15, 13 12.6 S 18.5 8.6, 22 7.5" fill="none" stroke="#d4d4da" strokeWidth="2.1" strokeLinecap="round" />
      <circle cx="6" cy="20.5" r="2" fill="#7fb0ff" />
      <circle cx="22" cy="7.5" r="2" fill="#b5e07a" />
    </svg>
  );
}

function Nav() {
  const state = useDataState();
  const navigate = useNavigate();
  return (
    <header className="nav-wrap">
      <nav className="nav container" aria-label="Main">
        <div className="nav-bar">
          <NavLink to="/" className="brand" aria-label="Mastery Curve — overview">
            <LogoMark />
            <span className="brand-name">Mastery Curve</span>
          </NavLink>
          <div className="nav-links">
            <NavLink to="/" end className="nav-link">
              Overview
            </NavLink>
            <NavLink to="/champions" className="nav-link">
              Champions
            </NavLink>
            <NavLink to="/about" className="nav-link">
              About
            </NavLink>
          </div>
          <div className="nav-search">
            {state.status === 'ready' ? (
              <ChampionSearch globalShortcut onSelect={(c) => navigate(`/champion/${c.key}`)} />
            ) : (
              <div className="csearch is-disabled" aria-hidden="true">
                <input type="text" disabled placeholder="Search champions" />
              </div>
            )}
          </div>
        </div>
      </nav>
    </header>
  );
}

function SyntheticBanner() {
  const state = useDataState();
  if (state.status !== 'ready' || !state.index.data.meta.synthetic) return null;
  return (
    <div className="banner" role="note">
      <b>Preview data</b> — synthetic, not real games
    </div>
  );
}

function Footer() {
  const state = useDataState();
  const meta = state.status === 'ready' ? state.index.data.meta : null;
  return (
    <footer className="footer">
      <div className="container footer-inner">
        <div className="footer-brand">
          <LogoMark size={20} />
          <span>Mastery Curve</span>
          {meta && <span className="faint">Data generated {fmtDate(meta.generatedAt)}</span>}
        </div>
        <p className="footer-legal">
          Mastery Curve isn’t endorsed by Riot Games and doesn’t reflect the views or opinions of Riot Games or anyone
          officially involved in producing or managing Riot Games properties. Riot Games and all associated properties
          are trademarks or registered trademarks of Riot Games, Inc.
        </p>
      </div>
    </footer>
  );
}

export function Layout({ children }: { children: ReactNode }) {
  return (
    <>
      <a href="#main" className="skip-link" onClick={(e) => {
        e.preventDefault();
        document.getElementById('main')?.focus();
      }}>
        Skip to content
      </a>
      <SyntheticBanner />
      <Nav />
      <main id="main" tabIndex={-1}>
        {children}
      </main>
      <Footer />
    </>
  );
}
