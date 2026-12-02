import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';
import type { Champion, Dataset } from '../types';
import { buildSearchIndex, type SearchIndex } from '../lib/search';
import { normalize } from '../lib/champ';

export interface DataIndex {
  data: Dataset;
  /** champions sorted by display name */
  champions: Champion[];
  byKey: Map<string, Champion>; // lower-case Data Dragon key → champion
  search: SearchIndex;
  icon: (key: string) => string;
}

type State = { status: 'loading' } | { status: 'error'; message: string } | { status: 'ready'; index: DataIndex };

const DataCtx = createContext<State>({ status: 'loading' });

function dataUrl(file: string) {
  return new URL(`data/${file}`, document.baseURI).toString();
}

async function tryFetch(file: string, signal: AbortSignal): Promise<Dataset | string> {
  const res = await fetch(dataUrl(file), { signal, cache: 'no-cache', headers: { Accept: 'application/json' } });
  if (!res.ok) return `data/${file} responded ${res.status} ${res.statusText}`.trim();
  const text = await res.text();
  try {
    return JSON.parse(text) as Dataset;
  } catch {
    return `data/${file} is not valid JSON`;
  }
}

async function fetchDataset(signal: AbortSignal): Promise<Dataset> {
  const res = await tryFetch('mastery.json', signal);
  if (typeof res === 'string') throw new Error(res);
  return res;
}

function buildIndex(data: Dataset): DataIndex {
  const champions = [...(data.champions ?? [])].sort((a, b) => a.name.localeCompare(b.name));
  const byKey = new Map<string, Champion>();
  for (const c of champions) byKey.set(normalize(c.key), c);
  const version = data.meta.ddragonVersion;
  return {
    data,
    champions,
    byKey,
    search: buildSearchIndex(champions),
    icon: (key: string) => `https://ddragon.leagueoflegends.com/cdn/${version}/img/champion/${key}.png`,
  };
}

export function DataProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<State>({ status: 'loading' });
  useEffect(() => {
    const ctrl = new AbortController();
    fetchDataset(ctrl.signal)
      .then((d) => {
        if (!d?.meta || !Array.isArray(d.champions)) throw new Error('mastery.json does not match the expected shape');
        setState({ status: 'ready', index: buildIndex(d) });
      })
      .catch((e: unknown) => {
        if (ctrl.signal.aborted) return;
        setState({ status: 'error', message: e instanceof Error ? e.message : String(e) });
      });
    return () => ctrl.abort();
  }, []);
  const value = useMemo(() => state, [state]);
  return <DataCtx.Provider value={value}>{children}</DataCtx.Provider>;
}

export function useDataState(): State {
  return useContext(DataCtx);
}

/** Only call below a component that renders after the data is ready. */
export function useData(): DataIndex {
  const s = useContext(DataCtx);
  if (s.status !== 'ready') throw new Error('useData() called before the dataset was loaded');
  return s.index;
}
