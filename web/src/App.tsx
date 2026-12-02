import { useEffect } from 'react';
import { HashRouter, Route, Routes, useLocation, Link } from 'react-router-dom';
import { DataProvider, useDataState } from './data/DataContext';
import { Layout } from './components/Layout';
import { OverviewPage } from './pages/overview/OverviewPage';
import { ChampionPage } from './pages/champion/ChampionPage';
import { ChampionsPage } from './pages/ChampionsPage';
import { AboutPage } from './pages/AboutPage';

function ScrollToTop() {
  const { pathname } = useLocation();
  useEffect(() => {
    window.scrollTo({ top: 0 });
  }, [pathname]);
  return null;
}

function NotFound() {
  return (
    <div className="container">
      <div className="panel error-box">
        <h2>Page not found</h2>
        <p className="muted" style={{ marginTop: 8 }}>
          That address doesn’t match a page. Try the <Link to="/" className="link">overview</Link> or search for a
          champion above.
        </p>
      </div>
    </div>
  );
}

function Gate() {
  const state = useDataState();
  if (state.status === 'loading') {
    return (
      <div className="loading" aria-live="polite">
        <div>
          Loading dataset…
          <div className="pulse" />
        </div>
      </div>
    );
  }
  if (state.status === 'error') {
    return (
      <div className="container">
        <div className="panel error-box" role="alert">
          <h2>The dataset couldn’t be loaded</h2>
          <p className="muted" style={{ margin: '8px 0 12px' }}>
            The site reads <code>data/mastery.json</code> next to <code>index.html</code>. Check that the analysis
            pipeline has written it, then reload.
          </p>
          <code>{state.message}</code>
        </div>
      </div>
    );
  }
  return (
    <Routes>
      <Route path="/" element={<OverviewPage />} />
      <Route path="/champions" element={<ChampionsPage />} />
      <Route path="/champion/:key" element={<ChampionPage />} />
      <Route path="/about" element={<AboutPage />} />
      <Route path="*" element={<NotFound />} />
    </Routes>
  );
}

export default function App() {
  return (
    <HashRouter>
      <DataProvider>
        <ScrollToTop />
        <Layout>
          <Gate />
        </Layout>
      </DataProvider>
    </HashRouter>
  );
}
