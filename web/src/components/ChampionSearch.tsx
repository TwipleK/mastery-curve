import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import type { Champion } from '../types';
import { useData } from '../data/DataContext';
import { searchChampions } from '../lib/search';
import { mainRoles, ROLE_LABEL } from '../lib/champ';
import { ChampIcon } from './ChampIcon';

interface Props {
  placeholder?: string;
  onSelect: (c: Champion) => void;
  exclude?: string[];
  /** bind "/" and Ctrl/Cmd+K to focus this box */
  globalShortcut?: boolean;
  ariaLabel?: string;
  className?: string;
  compact?: boolean;
}

export function ChampionSearch({
  placeholder = 'Search champions',
  onSelect,
  exclude,
  globalShortcut,
  ariaLabel = 'Search champions',
  className,
  compact,
}: Props) {
  const { search } = useData();
  const [q, setQ] = useState('');
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const inputRef = useRef<HTMLInputElement>(null);
  const listId = useId();

  const results = useMemo(() => {
    const ex = new Set(exclude ?? []);
    return searchChampions(search, q, 12)
      .filter((c) => !ex.has(c.key))
      .slice(0, 8);
  }, [search, q, exclude]);

  useEffect(() => setActive(-1), [q]);

  useEffect(() => {
    if (!globalShortcut) return;
    const onKey = (e: globalThis.KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      const typing = !!t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable);
      if ((e.key === 'k' || e.key === 'K') && (e.ctrlKey || e.metaKey)) {
        e.preventDefault();
        inputRef.current?.focus();
        inputRef.current?.select();
      } else if (e.key === '/' && !typing) {
        e.preventDefault();
        inputRef.current?.focus();
        inputRef.current?.select();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [globalShortcut]);

  const choose = (c: Champion | undefined) => {
    if (!c) return;
    onSelect(c);
    setQ('');
    setOpen(false);
    inputRef.current?.blur();
  };

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setOpen(true);
      setActive((a) => (results.length ? (a + 1) % results.length : -1));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActive((a) => (results.length ? (a <= 0 ? results.length - 1 : a - 1) : -1));
    } else if (e.key === 'Enter') {
      e.preventDefault();
      choose(results[active >= 0 ? active : 0]);
    } else if (e.key === 'Escape') {
      if (q) setQ('');
      else inputRef.current?.blur();
      setOpen(false);
    }
  };

  const showList = open && q.trim().length > 0;
  const activeId = active >= 0 ? `${listId}-opt-${active}` : undefined;

  return (
    <div className={`csearch${compact ? ' is-compact' : ''}${className ? ` ${className}` : ''}`}>
      <svg className="csearch-icon" width="15" height="15" viewBox="0 0 16 16" aria-hidden="true">
        <circle cx="7" cy="7" r="5" fill="none" stroke="currentColor" strokeWidth="1.6" />
        <path d="M11 11l3.2 3.2" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
      </svg>
      <input
        ref={inputRef}
        type="text"
        role="combobox"
        aria-label={ariaLabel}
        aria-expanded={showList}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-activedescendant={activeId}
        autoComplete="off"
        spellCheck={false}
        placeholder={placeholder}
        value={q}
        onChange={(e) => {
          setQ(e.target.value);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => window.setTimeout(() => setOpen(false), 120)}
        onKeyDown={onKeyDown}
      />
      {globalShortcut && !q && (
        <kbd className="csearch-kbd" aria-hidden="true">
          /
        </kbd>
      )}
      <ul id={listId} role="listbox" className="csearch-list" hidden={!showList} aria-label="Matching champions">
        {showList && results.length === 0 && <li className="csearch-empty">No champion matches “{q}”</li>}
        {showList &&
          results.map((c, i) => (
            <li
              key={c.key}
              id={`${listId}-opt-${i}`}
              role="option"
              aria-selected={i === active}
              className="csearch-opt"
              onMouseDown={(e) => {
                e.preventDefault();
                choose(c);
              }}
              onMouseEnter={() => setActive(i)}
            >
              <ChampIcon champKey={c.key} name={c.name} size={28} />
              <span className="csearch-name">{c.name}</span>
              <span className="csearch-meta">
                {mainRoles(c)
                  .slice(0, 2)
                  .map((r) => ROLE_LABEL[r])
                  .join(' / ')}
              </span>
            </li>
          ))}
      </ul>
    </div>
  );
}
