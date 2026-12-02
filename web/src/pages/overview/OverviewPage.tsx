import { useCallback, useMemo } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useData } from '../../data/DataContext';
import { useDocumentTitle, useRoleParam } from '../../lib/hooks';
import { isMetricId, type MetricId } from '../../lib/metrics';
import { playsRole } from '../../lib/champ';
import { Hero } from './Hero';
import { TierList } from './TierList';
import { Quadrant } from './Quadrant';
import { Leaderboards } from './Leaderboards';
import { ChampionTable } from './ChampionTable';

export function OverviewPage() {
  useDocumentTitle('');
  const { champions } = useData();
  const [role, setRole] = useRoleParam();
  const [params, setParams] = useSearchParams();
  const rawMetric = params.get('metric');
  const metric: MetricId = isMetricId(rawMetric) ? rawMetric : 'pickup';
  const setMetric = useCallback(
    (m: MetricId) =>
      setParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          if (m === 'pickup') next.delete('metric');
          else next.set('metric', m);
          return next;
        },
        { replace: true, preventScrollReset: true },
      ),
    [setParams],
  );

  const filtered = useMemo(() => champions.filter((c) => playsRole(c, role)), [champions, role]);

  return (
    <>
      <Hero />
      <TierList champs={filtered} role={role} setRole={setRole} metricId={metric} setMetric={setMetric} />
      <Quadrant champs={champions} role={role} setRole={setRole} />
      <Leaderboards champs={filtered} role={role} />
      <ChampionTable champs={filtered} role={role} setRole={setRole} />
    </>
  );
}
