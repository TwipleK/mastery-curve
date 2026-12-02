import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import type { Role } from '../types';
import { isRole } from './champ';

/** Observe an element's content-box width. */
export function useWidth<T extends HTMLElement>(fallback = 800): [React.RefObject<T | null>, number] {
  const ref = useRef<T | null>(null);
  const [width, setWidth] = useState(fallback);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    setWidth(el.clientWidth || fallback);
    const ro = new ResizeObserver((entries) => {
      const w = entries[0]?.contentRect.width;
      if (w) setWidth(Math.round(w));
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [fallback]);
  return [ref, width];
}

/** Role filter state stored in the URL query (?role=JUNGLE) so views are shareable. */
export function useRoleParam(): [Role | null, (r: Role | null) => void] {
  const [params, setParams] = useSearchParams();
  const raw = params.get('role');
  const role = isRole(raw) ? raw : null;
  const setRole = useCallback(
    (r: Role | null) => {
      setParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          if (r) next.set('role', r);
          else next.delete('role');
          return next;
        },
        { replace: true, preventScrollReset: true },
      );
    },
    [setParams],
  );
  return [role, setRole];
}

export function useMediaQuery(query: string): boolean {
  const [match, setMatch] = useState(() => typeof window !== 'undefined' && window.matchMedia(query).matches);
  useEffect(() => {
    const mq = window.matchMedia(query);
    const on = () => setMatch(mq.matches);
    on();
    mq.addEventListener('change', on);
    return () => mq.removeEventListener('change', on);
  }, [query]);
  return match;
}

export function useDocumentTitle(title: string) {
  useEffect(() => {
    document.title = title ? `${title} · Mastery Curve` : 'Mastery Curve — win rate vs. champion mastery';
  }, [title]);
}
